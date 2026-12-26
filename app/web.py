import base64
import os
import re
import uuid
from datetime import datetime, timezone, timedelta
from html import escape
from pathlib import Path
from urllib.parse import parse_qs

import requests
from storage import Bucket, FAILED, QUEUED, READY, WORKING

TEMPLATE = Path(__file__).with_name("page.html").read_text(encoding="utf-8")


def enqueue(uid):
    import boto3
    from botocore.config import Config
    client = boto3.client("sqs", endpoint_url="https://message-queue.api.cloud.yandex.net",
                          config=Config(connect_timeout=3, read_timeout=4, retries={"total_max_attempts": 2}),
                          region_name="ru-central1", aws_access_key_id=os.environ["ACCESS"],
                          aws_secret_access_key=os.environ["SECRET"])
    client.send_message(QueueUrl=os.environ["QUEUE"], MessageBody=uid)


def page(body, code=200, **headers):
    return {"statusCode": code, "headers": {"Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
            **headers}, "body": TEMPLATE.replace("<!--BODY-->", body)}


def form(error=""):
    return page(f"""<section class="form"><small>ИЗ ВИДЕО В PDF</small>
    <h1>Конспект лекции</h1><p>Добавьте запись с Яндекс Диска. Мы выделим главные мысли, определения и выводы.</p>
    <form method="post" action="/create">
    <label>Название лекции<input required name="title" maxlength="250" placeholder="Например, ВвОТ: Лекция № 1"></label>
    <label>Ссылка на видео<input required name="url" type="text" maxlength="2048" placeholder="https://disk.yandex.ru/i/…"></label>
    <aside>Публичный MP4 на русском языке · до 350 МиБ · до 60 минут</aside>
    <div class="error">{error}</div><button>Создать конспект <span>→</span></button>
    </form><aside>Название, ссылка и PDF будут видны всем посетителям.</aside></section>""", 400 if error else 200)


def card(job):
    uid, status = job["id"], job["status"]
    color = {FAILED: "red", READY: "green", QUEUED: "gray", WORKING: "blue"}[status]
    created = datetime.fromisoformat(job["created"]).astimezone(timezone(timedelta(hours=3)))
    url = escape(job["url"])
    link = f'<a href="{url}" rel="noreferrer" target="_blank">{url}</a>' if re.match("^https?://", url) else url
    result = ""
    if status == READY:
        result = f'<a class="download" href="/pdf?id={uid}">Скачать PDF ↓</a>'
    elif status == FAILED:
        result = '<div class="error">' + escape(job["error"]) + '</div>'
    interval = ""
    if "started" in job:
        def clock(ts):
            return datetime.fromtimestamp(ts, timezone(timedelta(hours=3))).strftime("%H:%M:%S")
        interval = " · Обработка " + clock(job["started"]) + " — "
        interval += clock(job["finished"]) if "finished" in job else "сейчас"
    return f"""<article><div class="row"><time>{created:%d.%m.%Y · %H:%M:%S} МСК</time>
        <b class="{color}">{status}</b></div><h2>{escape(job["title"])}</h2>
        <div>{link}</div><aside>ID · {uid}{interval}</aside>{result}</article>"""


def route(event, store):
    path = event.get("path") or event.get("requestContext", {}).get("path")
    if path == "/":
        return form()
    if path == "/create" and event.get("httpMethod") == "POST":
        body = event.get("body") or ""
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode()
        data = parse_qs(body)
        title, url = (data.get(key, [""])[0].strip() for key in ("title", "url"))
        if not title or not url:
            return form("Заполните оба обязательных поля.")
        if len(title) > 250 or len(url) > 2048:
            return form("Сократите название или ссылку.")
        uid = uuid.uuid4().hex
        job = dict(id=uid, created=datetime.now(timezone.utc).isoformat(), title=title, url=url, status=QUEUED)
        store.save(job)
        try:
            enqueue(uid)
        except Exception as exc:
            print(uid, "enqueue", type(exc).__name__, getattr(exc, "response", {}).get("Error", {}).get("Code"))
            current, etag = store.version(uid)
            if current["status"] == QUEUED:
                job.update(status=FAILED, error="Не удалось поставить задачу в очередь. Попробуйте позже.")
                store.save(job, expected=etag)
        return page("", 303, Location="/jobs")
    if path == "/jobs":
        jobs = store.jobs()
        cards = "".join(map(card, jobs)) or "<article>Пока нет задач. Создайте первый конспект.</article>"
        return page(f"""<small>ОБЩИЙ СПИСОК · {len(jobs)}</small><div class="row"><h1>Задачи</h1>
            <a href="/jobs">Обновить ↻</a></div>{cards}""")
    if path == "/pdf":
        uid = (event.get("queryStringParameters") or {}).get("id", "")
        if re.fullmatch("[0-9a-f]{32}", uid) and store.get(uid)["status"] == READY:
            content = store.request("GET", "pdf/" + uid + ".pdf").content
            return {"statusCode": 200, "isBase64Encoded": True, "headers": {
                "Content-Type": "application/pdf", "Content-Disposition": f'attachment; filename="notes-{uid}.pdf"',
                "Cache-Control": "private, no-store"}, "body": base64.b64encode(content).decode()}
    return page("Страница или документ не найдены.", 404)


def handler(event, context):
    try:
        return route(event, Bucket(context.token["access_token"]))
    except requests.HTTPError as exc:
        print("storage", exc.response.status_code)
        if exc.response.status_code == 404:
            return page("Документ не найден.", 404)
    except Exception as exc:
        print(type(exc).__name__)
    return page("Сервис временно недоступен. Обновите страницу.", 503)
