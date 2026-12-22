import requests
import os
import pandas as pd
import subprocess
import sys
import re

# URL Configuration
TAGS_URL = "https://api.github.com/repos/cov-lineages/pango-designation/tags"
CSV_URL = "https://raw.githubusercontent.com/cov-lineages/pango-designation/{tag}/lineages.csv"
ROOT = "/data/ucct/bi/references/refgenie"
CONFIG = f"{ROOT}/genome_config.yaml"
REFGENIE = "/data/ucct/bi/pipelines/micromamba/envs/refgenie_v0.12.1/bin/refgenie"
ALIAS_DIR = f"{ROOT}/alias/coronaviridae/pango_designations"
BASE_DIR = None  # Set in main(), after contacting GitHub.


def get_latest_tag():
    """Fetches the latest published tag from the repository."""
    response = requests.get(TAGS_URL, params={"per_page": 100}, timeout=30)
    if response.status_code == 200:
        tags = response.json()
        versions = [
            item["name"]
            for item in tags
            if re.fullmatch(r"v\d+(?:\.\d+)+", item["name"])
        ]
        if versions:
            return max(versions, key=lambda tag: tuple(map(int, tag[1:].split("."))))
    raise Exception("Failed to fetch repository tags.")


def clean_tag(tag):
    """Removes the leading 'v' if present to avoid duplicate names."""
    return tag.lstrip("v")


def get_local_versions():
    """Lists locally stored versions in subdirectories."""
    if not os.path.exists(BASE_DIR):
        return []
    return [d for d in os.listdir(BASE_DIR) if os.path.isdir(os.path.join(BASE_DIR, d))]


def download_new_version(tag):
    """Downloads the CSV file and stores it in a versioned subdirectory."""
    if not re.fullmatch(r"v\d+(?:\.\d+)+", tag):
        raise RuntimeError(f"Invalid Pango designation tag: {tag}")
    current_link = os.path.join(ALIAS_DIR, "latest.xlsx")
    if os.path.islink(current_link):
        current = os.path.basename(os.path.dirname(os.path.realpath(current_link)))
        if re.fullmatch(r"v\d+(?:\.\d+)+", current):
            if tuple(map(int, tag[1:].split("."))) < tuple(
                map(int, current[1:].split("."))
            ):
                raise RuntimeError(
                    f"Refusing to replace newer local tag {current} with {tag}"
                )
    clean_version = clean_tag(tag)  # Clean the version to avoid "vv"
    version_dir = os.path.join(BASE_DIR, f"v{clean_version}")  # Version folder
    csv_path = os.path.join(version_dir, f"lineages_v{clean_version}.csv")
    excel_path = os.path.join(version_dir, f"Lineages_Mutations_v{clean_version}.xlsx")

    if clean_version in [clean_tag(v) for v in get_local_versions()]:
        if not (os.path.getsize(csv_path) > 0 and os.path.getsize(excel_path) > 0):
            raise RuntimeError(f"Existing refgenie tag is incomplete: {version_dir}")
        subprocess.run(
            [
                REFGENIE,
                "seek",
                f"coronaviridae/pango_designations:v{clean_version}",
                "-c",
                CONFIG,
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        print(f"⚠️ Version v{clean_version} is already registered in refgenie.")
        update_latest_symlinks(csv_path, excel_path)
        return

    print(f"📥 Downloading new version to {csv_path}...")

    response = requests.get(CSV_URL.format(tag=tag), timeout=120)

    if response.status_code == 200:
        os.makedirs(version_dir, exist_ok=True)
        with open(csv_path, "w", encoding="utf-8") as f:
            f.write(f"# Version: {tag}\n")  # Add version as the first line
            f.write(response.text)  # Save CSV content
        print(f"✅ File saved at {csv_path}.")

        # 📌 🔥 Ensure Excel file is correctly generated 🔥 📌
        if os.path.exists(csv_path):
            print(f"📊 Generating Excel file: {excel_path} ...")
            generate_excel(csv_path, excel_path, tag)
        else:
            print(f"❌ ERROR: CSV file not found at {csv_path}.")

        if not (os.path.getsize(csv_path) > 0 and os.path.getsize(excel_path) > 0):
            raise RuntimeError(f"Download is incomplete: {version_dir}")
        subprocess.run(
            [
                REFGENIE,
                "add",
                f"coronaviridae/pango_designations:v{clean_version}",
                "-p",
                os.path.abspath(version_dir),
                "-s",
                '{"pango_designations":"."}',
                "-c",
                CONFIG,
            ],
            check=True,
        )
        update_latest_symlinks(csv_path, excel_path)
    else:
        raise RuntimeError(
            f"Error downloading lineages.csv for {tag}: HTTP {response.status_code}"
        )


def generate_excel(csv_path, excel_path, version):
    """Generates an Excel file with unique lineages from the CSV and includes the version."""
    try:
        print(f"📂 Reading CSV: {csv_path}")

        df = pd.read_csv(csv_path, comment="#")  # Ignore version line
        print("📌 Detected columns in CSV:", df.columns)

        if "lineage" not in df.columns:
            raise RuntimeError("The lineage column is missing from the downloaded CSV")

        unique_lineages = df["lineage"].dropna().unique()
        unique_df = pd.DataFrame(unique_lineages, columns=["Unique lineages"])

        # Create an Excel workbook with one sheet for lineages and another for the version
        with pd.ExcelWriter(excel_path, engine="openpyxl") as writer:
            unique_df.to_excel(writer, sheet_name="Lineages", index=False)

            # Add the version in a second sheet
            wb = writer.book
            ws_version = wb.create_sheet(title="Metadata")
            ws_version.append(["Version", version])

            print(f"✅ Excel file generated at {excel_path} with version included.")

    except Exception as e:
        raise RuntimeError(f"ERROR generating Excel file: {e}") from e


def update_latest_symlinks(latest_csv_path, latest_excel_path):
    """Updates symbolic links 'latest.csv' and 'latest.xlsx'."""
    latest_csv_symlink = os.path.join(ALIAS_DIR, "latest.csv")
    latest_excel_symlink = os.path.join(ALIAS_DIR, "latest.xlsx")

    for symlink, target in [
        (latest_csv_symlink, latest_csv_path),
        (latest_excel_symlink, latest_excel_path),
    ]:
        alias_target = os.path.join(
            ALIAS_DIR,
            os.path.basename(os.path.dirname(target)),
            os.path.basename(target),
        )
        if not os.path.isfile(alias_target):
            raise RuntimeError(f"Missing refgenie alias file: {alias_target}")
        if os.path.lexists(symlink) and not os.path.islink(symlink):
            raise RuntimeError(f"Refusing to replace non-symlink: {symlink}")
        temporary = f"{symlink}.{os.getpid()}.tmp"
        os.symlink(os.path.relpath(alias_target, ALIAS_DIR), temporary)
        os.replace(temporary, symlink)
        print(f"🔗 Symbolic link '{symlink}' now points to {alias_target}")


if __name__ == "__main__":
    try:
        latest_tag = get_latest_tag()
        digest = subprocess.check_output(
            [REFGENIE, "alias", "get", "-a", "coronaviridae", "-c", CONFIG],
            text=True,
        ).strip()
        BASE_DIR = f"{ROOT}/data/{digest}/pango_designations"
        download_new_version(latest_tag)
    except Exception as e:
        print(f"❌ GENERAL ERROR: {e}")
        sys.exit(1)
