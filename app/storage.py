import json
import os
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

QUEUED, WORKING, READY, FAILED = "В очереди", "В обработке", "Успешно завершено", "Ошибка"


class Bucket:
    def __init__(self, token):
        self.base = "https://storage.yandexcloud.net/" + os.environ["BUCKET"] + "/"
        self.http = requests.Session()
        self.http.headers["Authorization"] = "Bearer " + token
        self.http.mount("https://", HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=0.4, status_forcelist=(429, 500, 502, 503, 504))))

    def request(self, method, key, **kwargs):
        r = self.http.request(method, self.base + key, timeout=(5, 50), **kwargs)
        r.raise_for_status()
        return r

    def put(self, key, data, mime):
        self.request("PUT", key, data=data, headers={"Content-Type": mime})

    def save(self, job, *, expected=None):
        headers = {"Content-Type": "application/json"}
        if expected:
            headers["If-Match"] = expected
        try:
            self.request("PUT", "jobs/" + job["id"] + ".json",
                         data=json.dumps(job, ensure_ascii=False).encode(), headers=headers)
        except requests.HTTPError as error:
            if expected and error.response.status_code == 412:
                return False
            raise
        return True

    def version(self, uid):
        response = self.request("GET", "jobs/" + uid + ".json")
        return response.json(), response.headers["ETag"]

    def get(self, uid):
        return self.request("GET", "jobs/" + uid + ".json").json()

    def keys(self, prefix):
        params = {"list-type": "2", "prefix": prefix}
        while True:
            root = ET.fromstring(self.request("GET", "", params=params).content)
            for elem in root.findall("{*}Contents/{*}Key"):
                yield elem.text
            token = root.findtext("{*}NextContinuationToken")
            if not token:
                break
            params["continuation-token"] = token

    def jobs(self):
        with ThreadPoolExecutor(8) as pool:
            jobs = pool.map(self.get, [key[5:-5] for key in self.keys("jobs/") if key.endswith(".json")])
            return sorted(jobs, key=lambda x: x["created"], reverse=True)
