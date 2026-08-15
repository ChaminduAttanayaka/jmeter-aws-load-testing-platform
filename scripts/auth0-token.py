#!/usr/bin/env python3
import argparse
import json
import os
import re
import ssl
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request


VAR_PATTERN = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def collect_variables(collection, environment):
    variables = {}

    for item in collection.get("variable", []):
        if isinstance(item, dict) and item.get("key"):
            variables[str(item["key"])] = str(item.get("value", ""))

    for item in environment.get("values", []):
        if (
            isinstance(item, dict)
            and item.get("key")
            and item.get("enabled", True) is not False
        ):
            variables[str(item["key"])] = str(item.get("value", ""))

    return variables


def resolve(value, variables):
    if value is None:
        return ""

    value = str(value)

    for _ in range(10):
        new_value = VAR_PATTERN.sub(
            lambda m: variables.get(m.group(1).strip(), m.group(0)),
            value,
        )

        if new_value == value:
            break

        value = new_value

    return value


def walk(items, parents=None):
    parents = parents or []

    for item in items or []:
        if not isinstance(item, dict):
            continue

        name = str(item.get("name", ""))

        if isinstance(item.get("request"), dict):
            yield parents + [name], item

        if isinstance(item.get("item"), list):
            yield from walk(item["item"], parents + [name])


def find_auth0_request(collection):
    for _, item in walk(collection.get("item", [])):
        name = str(item.get("name", "")).strip().lower()

        if (
            name == "[auth0] token request"
            or name.endswith("[auth0] token request")
        ):
            return item

    return None


def build_request(item, variables):
    request = item["request"]

    method = str(
        request.get("method", "POST")
    ).upper()

    url_obj = request.get("url", "")

    if isinstance(url_obj, dict):
        raw_url = url_obj.get("raw", "")
    else:
        raw_url = str(url_obj)

    url = resolve(raw_url, variables)

    headers = {}

    for header in request.get("header", []):
        if (
            not isinstance(header, dict)
            or header.get("disabled") is True
        ):
            continue

        key = resolve(header.get("key", ""), variables)
        value = resolve(header.get("value", ""), variables)

        if key:
            headers[key] = value

    body = request.get("body") or {}
    mode = body.get("mode")
    data = None

    if mode == "urlencoded":
        pairs = []

        for field in body.get("urlencoded", []):
            if (
                not isinstance(field, dict)
                or field.get("disabled") is True
            ):
                continue

            pairs.append(
                (
                    resolve(field.get("key", ""), variables),
                    resolve(field.get("value", ""), variables),
                )
            )

        data = urllib.parse.urlencode(
            pairs
        ).encode("utf-8")

        headers.setdefault(
            "Content-Type",
            "application/x-www-form-urlencoded",
        )

    elif mode == "raw":
        data = resolve(
            body.get("raw", ""),
            variables,
        ).encode("utf-8")

    if not url.lower().startswith(("https://", "http://")):
        raise RuntimeError("Resolved Auth0 URL is invalid.")

    return method, url, headers, data


def write_token_atomic(path, token):
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)

    fd, tmp_path = tempfile.mkstemp(
        prefix=".auth0-token-",
        dir=directory,
        text=True,
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token)

        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)

    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--collection", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--timeout", type=int, default=30)

    args = parser.parse_args()

    collection = load_json(args.collection)
    environment = load_json(args.environment)

    auth_item = find_auth0_request(collection)

    if auth_item is None:
        print("[auth0] No [Auth0] token request found.")
        return 2

    variables = collect_variables(collection, environment)

    method, url, headers, data = build_request(
        auth_item,
        variables,
    )

    safe_url = urllib.parse.urlsplit(url)._replace(query="").geturl()

    print("[auth0] Request URL:", safe_url)
    print("[auth0] Method:", method)
    print("[auth0] Client certificate: NOT USED")

    http_request = urllib.request.Request(
        url=url,
        data=data,
        headers=headers,
        method=method,
    )

    context = ssl.create_default_context()

    try:
        with urllib.request.urlopen(
            http_request,
            timeout=args.timeout,
            context=context,
        ) as response:
            status = response.status
            payload = response.read().decode("utf-8", errors="replace")

    except urllib.error.HTTPError as exc:
        payload = exc.read().decode("utf-8", errors="replace")

        print("[auth0] HTTP status:", exc.code)

        try:
            obj = json.loads(payload)
            print("[auth0] Error:", obj.get("error", "HTTP error"))
            print("[auth0] Description:", obj.get("error_description", ""))

        except Exception:
            print("[auth0] Auth0 returned a non-success response.")

        return 1

    except Exception as exc:
        print(
            "[auth0] Connection failed:",
            type(exc).__name__,
            str(exc),
        )
        return 1

    print("[auth0] HTTP status:", status)

    try:
        obj = json.loads(payload)

    except Exception:
        print("[auth0] Response was not valid JSON.")
        return 1

    token = obj.get("access_token")

    if not token:
        print("[auth0] access_token was missing from successful response.")
        return 1

    write_token_atomic(args.output, str(token))

    print("[auth0] access_token acquired successfully.")

    expires_in = obj.get("expires_in")

    if expires_in is not None:
        print("[auth0] expires_in:", expires_in, "seconds")

    return 0


if __name__ == "__main__":
    sys.exit(main())
