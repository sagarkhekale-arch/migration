import csv
import io
import json
import logging
import os
import sys
import time
from datetime import date

import gspread
import requests
from google.oauth2.service_account import Credentials

TOKEN = os.getenv("SHEET_TOKEN")
SERVICE_ACCOUNT_JSON = os.getenv("SERVICE_ACCOUNT_JSON")

SPREADSHEET_ID = "1IcDBKZgGvXG_2E_Lkw1X0hsLINcYtY5dqx3lIvVtRgE"
SHEET_NAME = "Sheet5"

API_URL = "https://internalsmaug.shadowfax.in/payout_configurator/bulk-assign-v3-structure/"
MAIL_IDS = "['jatin.gupta@shadowfax.in,sagar.khekale@shadowfax.in,nikhil.kundu@shadowfax.in']"

RIDER_COL = "rider_id"
STRUCTURE_COL = "structure"

RETRY_DELAY = 60
REQUEST_TIMEOUT = 60
MAX_RETRIES = 3

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("migration")


def get_credentials():
    if SERVICE_ACCOUNT_JSON:
        info = json.loads(SERVICE_ACCOUNT_JSON)
        return Credentials.from_service_account_info(info, scopes=SCOPES)
    raise ValueError("SERVICE_ACCOUNT_JSON env var not set")


def get_sheet_data():
    creds = get_credentials()
    client = gspread.authorize(creds)
    sheet = client.open_by_key(SPREADSHEET_ID).worksheet(SHEET_NAME)
    records = sheet.get_all_records()
    log.info("Fetched %d rows", len(records))
    return records


def build_csv(records):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["rider_id", "payout_structure_id", "start_date(YYYY-MM-DD)"])
    today = date.today().isoformat()
    for r in records:
        rider = r.get(RIDER_COL) or r.get("rider_id") or r.get("Rider ID") or ""
        struct = r.get(STRUCTURE_COL) or r.get("structure") or r.get("Payout Structure") or ""
        if rider:
            writer.writerow([rider, struct, today])
    return output.getvalue()


def upload_csv(csv_text):
    boundary = "----MigrationBoundary" + str(int(time.time()))
    parts = []

    parts.append(f"--{boundary}")
    parts.append('Content-Disposition: form-data; name="file"; filename="migration.csv"')
    parts.append("Content-Type: text/csv")
    parts.append("")
    parts.append(csv_text)

    parts.append(f"--{boundary}")
    parts.append('Content-Disposition: form-data; name="mail_ids"')
    parts.append("")
    parts.append(MAIL_IDS)

    parts.append(f"--{boundary}--")
    parts.append("")

    body = "\r\n".join(parts)

    headers = {
        "Authorization": TOKEN,
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.post(API_URL, headers=headers, data=body, timeout=REQUEST_TIMEOUT)
            if resp.status_code == 429:
                wait = RETRY_DELAY * attempt
                log.warning("429 rate limited (attempt %d) | wait %ds", attempt, wait)
                time.sleep(wait)
                continue
            if resp.status_code >= 400:
                log.warning("Attempt %d failed: HTTP %s | body: %s", attempt, resp.status_code, resp.text[:300])
                if attempt < MAX_RETRIES:
                    time.sleep(2 ** attempt)
                continue
            log.info("Upload succeeded: HTTP %s | %s", resp.status_code, resp.text[:300])
            return True
        except Exception as exc:
            log.warning("Attempt %d failed: %s", attempt, exc)
            if attempt < MAX_RETRIES:
                time.sleep(2 ** attempt)

    log.error("Upload failed after %d attempts", MAX_RETRIES)
    return False


def main():
    if not TOKEN:
        log.error("SHEET_TOKEN env var not set")
        return 1

    try:
        records = get_sheet_data()
    except Exception as exc:
        log.error("Sheet read failed: %s", exc)
        return 1

    csv_text = build_csv(records)
    log.info("Built CSV with %d data rows", len(records))

    if not upload_csv(csv_text):
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
