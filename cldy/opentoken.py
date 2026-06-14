import os

import requests
import urllib3
import pandas as pd
from dotenv import load_dotenv


def get_opentoken():
    urllib3.disable_warnings()
    url = 'https://frontdoor.apptio.com/service/apikeylogin'
    payload = {
        'keyAccess': os.getenv('APPTIO_KEY_ACCESS'),
        'keySecret': os.getenv('APPTIO_KEY_SECRET')
    }

    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }

    result = requests.post(url, json=payload, headers=headers, verify=False)
    var = result.cookies.get_dict()

    return var['apptio-opentoken']


def get_business_mappings(apptio_opentoken):
    url = 'https://api.cloudability.com/v3/business-mappings/dimensions'

    headers = {
        'Content-Type': 'application/json',
        'apptio-opentoken': str(apptio_opentoken),
        'apptio-current-enviornment': 'prod',
        'Cookie': f'apptio-opentoken={apptio_opentoken}',
    }

    response = requests.get(url, headers=headers, verify=False)
    var = response.json()

    return var['data']


def create_business_mapping(apptio_opentoken):
   ... 
