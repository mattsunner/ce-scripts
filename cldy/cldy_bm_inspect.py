"""
cldy_bm_inspect.py

Read-only inspection of a deployed Cloudability Business Dimension.
Prints the full schema (name, kind, defaultValue, statements) for the
named mapping without making any changes.

Required environment variables:
  APPTIO_KEY_ACCESS   - Apptio Frontdoor API key access identifier
  APPTIO_KEY_SECRET   - Apptio Frontdoor API key secret

Optional environment variables:
  APPTIO_ENVIRONMENT  - Apptio environment ID (default: prod)
  MAPPING_NAME        - Display name of the mapping to inspect
                        (default: RG Tag Compliance)
"""

import json
import logging
import os
import sys

import requests
import urllib3
from dotenv import load_dotenv

load_dotenv()

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

FRONTDOOR_AUTH_URL = "https://frontdoor.apptio.com/service/apikeylogin"
CLOUDABILITY_BASE_URL = "https://api.cloudability.com/v3"

MAPPING_NAME = os.getenv("MAPPING_NAME", "RG Tag Compliance")
APPTIO_ENVIRONMENT = os.getenv("APPTIO_ENVIRONMENT", "prod")

REQUEST_TIMEOUT = 30


def get_opentoken() -> str:
    key_access = os.getenv("APPTIO_KEY_ACCESS")
    key_secret = os.getenv("APPTIO_KEY_SECRET")

    if not key_access or not key_secret:
        log.error("APPTIO_KEY_ACCESS and APPTIO_KEY_SECRET must be set.")
        sys.exit(1)

    try:
        response = requests.post(
            FRONTDOOR_AUTH_URL,
            json={"keyAccess": key_access, "keySecret": key_secret},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            verify=False,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Authentication failed: %s", exc)
        log.error("Response: %s", exc.response.text if exc.response else "N/A")
        sys.exit(1)
    except requests.RequestException as exc:
        log.error("Authentication error: %s", exc)
        sys.exit(1)

    token = response.cookies.get("apptio-opentoken")
    if not token:
        log.error("No apptio-opentoken cookie returned. Check credentials.")
        sys.exit(1)

    log.info("Authenticated successfully.")
    return token


def build_headers(opentoken: str) -> dict:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "apptio-opentoken": opentoken,
        "apptio-environmentid": APPTIO_ENVIRONMENT,
        "Cookie": f"apptio-opentoken={opentoken}",
    }


def list_mappings(opentoken: str) -> list:
    url = f"{CLOUDABILITY_BASE_URL}/business-mappings/dimensions"
    try:
        response = requests.get(
            url, headers=build_headers(opentoken), verify=False, timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Failed to list business mappings: %s", exc)
        log.error("Response: %s", exc.response.text if exc.response else "N/A")
        sys.exit(1)

    data = response.json()
    return data.get("result", data.get("data", []))


def get_mapping_by_index(opentoken: str, index: int) -> dict:
    url = f"{CLOUDABILITY_BASE_URL}/business-mappings/{index}"
    try:
        response = requests.get(
            url, headers=build_headers(opentoken), verify=False, timeout=REQUEST_TIMEOUT
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Failed to fetch mapping at index %d: %s", index, exc)
        log.error("Response: %s", exc.response.text if exc.response else "N/A")
        sys.exit(1)

    data = response.json()
    return data.get("result", data.get("data", data))


def main() -> None:
    log.info("Inspecting mapping '%s' in environment '%s'.", MAPPING_NAME, APPTIO_ENVIRONMENT)

    opentoken = get_opentoken()

    log.info("Fetching mapping list...")
    mappings = list_mappings(opentoken)

    target = next((m for m in mappings if m.get("name") == MAPPING_NAME), None)
    if not target:
        names = [m.get("name") for m in mappings]
        log.error("No mapping named '%s' found. Available mappings: %s", MAPPING_NAME, names)
        sys.exit(1)

    index = target["index"]
    log.info("Found '%s' at index %d. Fetching full schema...", MAPPING_NAME, index)

    # Check whether the list response already includes statements.
    if "statements" in target:
        log.info("Statements present in list response — no secondary fetch needed.")
        schema = target
    else:
        schema = get_mapping_by_index(opentoken, index)

    print(json.dumps(schema, indent=2))


if __name__ == "__main__":
    main()
