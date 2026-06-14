"""
create_tagging_compliance_mapping.py

Creates or updates a Cloudability Business Dimension for Azure Resource Group
tagging compliance via the Apptio Cloudability v3 API.

Compliance criteria:
  - TAG['cldy:azure:resourcegrouptag:costcenterbus'] must exist, not be empty,
    and either match ^[a-z]{3}\\d{2}$ (case-insensitive; e.g. ABC12) or equal
    "shared" (case-insensitive; e.g. Shared, SHARED, shared)
  - TAG['cldy:azure:resourcegrouptag:supportdistlist'] must exist and not be empty
  - TAG['cldy:azure:resourcegrouptag:application'] must exist and not be empty
  - TAG['cldy:azure:resourcegrouptag:ownerupn'] must exist and not be empty
  - TAG['cldy:azure:resourcegrouptag:leanixuniqueid'] must exist and not be empty
  - TAG['cldy:azure:resourcegrouptag:department'] must exist and not be empty

Tag namespace note:
  Cloudability namespaces Azure resource group tags on ingest using the prefix
  cldy:azure:resourcegrouptag:. Bare tag key names (e.g. TAG['costcenterbus'])
  do not resolve and cause !EXISTS to evaluate true for every row.

Statement structure and rationale:
  Binary output: Compliant or Non-Compliant only.

  !(FIND) negation is not supported by this Cloudability environment, so the
  costcenterbus regex check still requires two statements. All other tag
  checks are collapsed into a single OR statement.

  Full evaluation sequence:

    [S1] any tag missing/empty (incl. costcenterbus)  -> Non-Compliant
    [S2] costcenterbus FIND /regex/ pass              -> Compliant
    [S3] costcenterbus EXISTS catch-all (regex miss)  -> Non-Compliant
         defaultValue                                 -> Compliant (should not
                                                        be reached in practice)

Required environment variables:
  APPTIO_KEY_ACCESS   - Apptio Frontdoor API key access identifier
  APPTIO_KEY_SECRET   - Apptio Frontdoor API key secret

Optional environment variables:
  APPTIO_ENVIRONMENT  - Apptio environment ID (default: prod)
  MAPPING_NAME        - Display name for the Business Dimension
                        (default: RG Tag Compliance)
  DRY_RUN             - Set to '1' to print the payload without calling the API

Notes:
  - SSL verification is disabled to match existing client patterns.
  - The script performs an upsert: if a dimension with the same name already
    exists it is updated in place; otherwise a new one is created.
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
DRY_RUN = os.getenv("DRY_RUN", "0").strip() == "1"

REQUEST_TIMEOUT = 30  # seconds

TAG_COSTCENTERBUS   = "Cost Center"
TAG_SUPPORTDISTLIST = "SupportDistList"
TAG_APPLICATION     = "Application"
TAG_OWNERUPN        = "Owner"
TAG_LEANIXUNIQUEID  = "LeanIX"
TAG_DEPARTMENT      = "Department"


def get_opentoken() -> str:
    """
    Exchange Apptio Frontdoor API key credentials for a session opentoken.
    """
    key_access = os.getenv("APPTIO_KEY_ACCESS")
    key_secret = os.getenv("APPTIO_KEY_SECRET")

    if not key_access or not key_secret:
        log.error(
            "APPTIO_KEY_ACCESS and APPTIO_KEY_SECRET must be set in the environment."
        )
        sys.exit(1)

    payload = {"keyAccess": key_access, "keySecret": key_secret}
    headers = {"Content-Type": "application/json", "Accept": "application/json"}

    try:
        response = requests.post(
            FRONTDOOR_AUTH_URL,
            json=payload,
            headers=headers,
            verify=False,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Authentication request failed: %s", exc)
        log.error("Response body: %s", exc.response.text if exc.response else "N/A")
        sys.exit(1)
    except requests.RequestException as exc:
        log.error("Authentication request error: %s", exc)
        sys.exit(1)

    token = response.cookies.get("apptio-opentoken")
    if not token:
        log.error(
            "Authentication succeeded but no 'apptio-opentoken' cookie was returned. "
            "Verify that APPTIO_KEY_ACCESS and APPTIO_KEY_SECRET are correct."
        )
        sys.exit(1)

    log.info("Successfully obtained apptio-opentoken.")
    return token


def build_headers(opentoken: str) -> dict:
    """
    Construct the common header set for Cloudability v3 API calls.
    """
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "apptio-opentoken": opentoken,
        "apptio-environmentid": APPTIO_ENVIRONMENT,
        "Cookie": f"apptio-opentoken={opentoken}",
    }


def get_business_mappings(opentoken: str) -> list:
    """
    Retrieve all existing Business Dimensions from Cloudability.
    """
    url = f"{CLOUDABILITY_BASE_URL}/business-mappings/dimensions"

    try:
        response = requests.get(
            url,
            headers=build_headers(opentoken),
            verify=False,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Failed to retrieve existing business mappings: %s", exc)
        log.error("Response body: %s", exc.response.text if exc.response else "N/A")
        sys.exit(1)

    data = response.json()
    return data.get("result", data.get("data", []))


def find_existing_mapping(mappings: list, name: str) -> dict | None:
    """Return the first mapping whose name matches, or None."""
    for mapping in mappings:
        if mapping.get("name") == name:
            return mapping
    return None


def build_mapping_payload() -> dict:
    """
    Build the Business Dimension payload for RG-level tagging compliance.

    S1 catches any missing or empty tag across all six required tags in a
    single OR expression. Items passing S1 are guaranteed to have all six
    tags present and non-empty, so S2 only needs to test the regex.
    !(FIND) negation is unsupported, so S3 acts as an EXISTS catch-all for
    the regex miss case.

    Regex note:
      {{3}} and {{2}} in the f-string produce literal {3} and {2} in the
      serialised expression. [0-9] is used instead of \\d for compatibility
      with this Cloudability environment's regex engine.
    """
    statements = [
        {
            # S1: any required tag is absent or empty -> Non-Compliant.
            "matchExpression": (
                f"!EXISTS TAG['{TAG_SUPPORTDISTLIST}'] || TAG['{TAG_SUPPORTDISTLIST}'] == '' "
                f"|| !EXISTS TAG['{TAG_APPLICATION}'] || TAG['{TAG_APPLICATION}'] == '' "
                f"|| !EXISTS TAG['{TAG_OWNERUPN}'] || TAG['{TAG_OWNERUPN}'] == '' "
                f"|| !EXISTS TAG['{TAG_LEANIXUNIQUEID}'] || TAG['{TAG_LEANIXUNIQUEID}'] == '' "
                f"|| !EXISTS TAG['{TAG_DEPARTMENT}'] || TAG['{TAG_DEPARTMENT}'] == '' "
                f"|| !EXISTS TAG['{TAG_COSTCENTERBUS}'] || TAG['{TAG_COSTCENTERBUS}'] == ''"
            ),
            "valueExpression": "'Non-Compliant'",
        },
        {
            # S2: all tags present/non-empty and costcenterbus matches format or is "Shared" (any case).
            "matchExpression": (
                f"TAG['{TAG_COSTCENTERBUS}'] FIND /^[a-z]{{3}}[0-9]{{2}}$/"
                f" || TAG['{TAG_COSTCENTERBUS}'] FIND /^shared$/"
            ),
            "valueExpression": "'Compliant'",
        },
        {
            # S3: costcenterbus exists and non-empty but failed the regex.
            # Catch-all; defaultValue should not be reached in practice.
            "matchExpression": f"EXISTS TAG['{TAG_COSTCENTERBUS}']",
            "valueExpression": "'Non-Compliant'",
        },
    ]

    return {
        "name": MAPPING_NAME,
        "kind": "BUSINESS_DIMENSION",
        "defaultValue": "Compliant",
        "statements": statements,
    }


def create_business_mapping(opentoken: str, payload: dict) -> dict:
    """POST a new Business Dimension to Cloudability."""
    url = f"{CLOUDABILITY_BASE_URL}/business-mappings"

    try:
        response = requests.post(
            url,
            headers=build_headers(opentoken),
            json=payload,
            verify=False,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error("Create request failed with status %s", exc.response.status_code)
        log.error("Response body: %s", exc.response.text)
        sys.exit(1)

    return response.json()


def update_business_mapping(opentoken: str, index: int, payload: dict) -> dict:
    """PUT (full replacement) of an existing Business Dimension."""
    url = f"{CLOUDABILITY_BASE_URL}/business-mappings/{index}"
    payload["index"] = index

    try:
        response = requests.put(
            url,
            headers=build_headers(opentoken),
            json=payload,
            verify=False,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
    except requests.HTTPError as exc:
        log.error(
            "Update request failed with status %s", exc.response.status_code
        )
        log.error("Response body: %s", exc.response.text)
        sys.exit(1)

    return response.json()


def main() -> None:
    log.info(
        "Starting Cloudability tagging compliance mapping deployment "
        "(mapping name: '%s', environment: '%s', dry_run: %s).",
        MAPPING_NAME,
        APPTIO_ENVIRONMENT,
        DRY_RUN,
    )

    payload = build_mapping_payload()

    if DRY_RUN:
        log.info(
            "DRY RUN - payload that would be submitted:\n%s",
            json.dumps(payload, indent=2),
        )
        log.info("DRY RUN - statement count: %d", len(payload["statements"]))
        log.info("DRY RUN - no changes made to Cloudability.")
        return

    opentoken = get_opentoken()

    log.info("Fetching existing business mappings...")
    existing_mappings = get_business_mappings(opentoken)
    existing = find_existing_mapping(existing_mappings, MAPPING_NAME)

    if existing:
        index = existing["index"]
        log.info(
            "Mapping '%s' exists at index %d - updating in place.",
            MAPPING_NAME,
            index,
        )
        result = update_business_mapping(opentoken, index, payload)
        log.info("Update complete.")
    else:
        log.info("Mapping '%s' not found - creating.", MAPPING_NAME)
        result = create_business_mapping(opentoken, payload)
        log.info("Create complete.")

    log.info("API response:\n%s", json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
