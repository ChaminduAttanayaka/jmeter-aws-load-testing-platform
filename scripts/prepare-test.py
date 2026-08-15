#!/usr/bin/env python3

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse, parse_qsl


# ============================================================
# LOGGING
# ============================================================

def log(message):
    print(f"[prepare-test] {message}")


def fail(message):
    print(f"[prepare-test] ERROR: {message}", file=sys.stderr)
    sys.exit(1)


# ============================================================
# POSTMAN -> JMETER VARIABLES
# ============================================================

POSTMAN_VARIABLE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def convert_variables(value):
    """
    Postman:

        {{host-ext}}
        {{token}}

    becomes JMeter:

        ${host-ext}
        ${token}
    """

    if value is None:
        return ""

    return POSTMAN_VARIABLE.sub(
        lambda match: "${" + match.group(1).strip() + "}",
        str(value),
    )


# ============================================================
# XML HELPERS
# ============================================================

def string_prop(name, value=""):
    element = ET.Element(
        "stringProp",
        {"name": name},
    )
    element.text = "" if value is None else str(value)
    return element


def bool_prop(name, value):
    element = ET.Element(
        "boolProp",
        {"name": name},
    )
    element.text = "true" if value else "false"
    return element


def collection_prop(name):
    return ET.Element(
        "collectionProp",
        {"name": name},
    )


def int_prop(name, value):
    element = ET.Element(
        "intProp",
        {"name": name},
    )
    element.text = str(value)
    return element


def create_constant_throughput_timer(throughput_rpm):
    """
    Create a JMeter Constant Throughput Timer.

    Pipeline input is requests/minute (RPM).
    JMeter ConstantThroughputTimer natively uses samples/minute,
    therefore the pipeline value is passed directly without conversion.

    IMPORTANT:
    JMeter 5.6.3 expects DoubleProperty XML in this exact form:

        <doubleProp>
            <name>throughput</name>
            <value>1200.0</value>
            <savedValue>0.0</savedValue>
        </doubleProp>

    These are plain child elements, NOT nested <stringProp> nodes.

    calcMode=2:
      All active threads in the current Thread Group.

    A throughput of 0 disables the timer.
    """

    throughput_per_minute = float(throughput_rpm)

    timer = ET.Element(
        "ConstantThroughputTimer",
        {
            "guiclass": "TestBeanGUI",
            "testclass": "ConstantThroughputTimer",
            "testname": (
                f"Target Throughput - {throughput_rpm:g} RPM"
            ),
            "enabled": "true",
        },
    )

    double_prop = ET.SubElement(
        timer,
        "doubleProp",
    )

    name_element = ET.SubElement(
        double_prop,
        "name",
    )
    name_element.text = "throughput"

    value_element = ET.SubElement(
        double_prop,
        "value",
    )
    value_element.text = str(throughput_per_minute)

    saved_value_element = ET.SubElement(
        double_prop,
        "savedValue",
    )
    saved_value_element.text = "0.0"

    timer.append(
        int_prop(
            "calcMode",
            2,
        )
    )

    return timer



def create_http_arguments_container():
    """
    Create the JMeter HTTPsampler.Arguments object correctly.

    JMeter expects HTTPsampler.Arguments to be an Arguments object
    containing a nested Arguments.arguments collection.
    """

    arguments = ET.Element(
        "elementProp",
        {
            "name": "HTTPsampler.Arguments",
            "elementType": "Arguments",
            "guiclass": "HTTPArgumentsPanel",
            "testclass": "Arguments",
            "enabled": "true",
        },
    )

    collection = ET.SubElement(
        arguments,
        "collectionProp",
        {
            "name": "Arguments.arguments",
        },
    )

    return arguments, collection


# ============================================================
# LOAD JSON
# ============================================================

def load_json(filename):
    try:
        with open(filename, "r", encoding="utf-8") as file:
            return json.load(file)
    except Exception as exc:
        fail(f"Unable to read {filename}: {exc}")


# ============================================================
# POSTMAN VARIABLES
# ============================================================

def get_collection_variables(collection):
    variables = {}

    for variable in collection.get("variable", []):
        if not isinstance(variable, dict):
            continue

        key = variable.get("key")

        if not key:
            continue

        value = variable.get("value")

        if value is None:
            value = variable.get("initialValue", "")

        variables[key] = "" if value is None else str(value)

    return variables


def get_environment_variables(environment):
    variables = {}

    for variable in environment.get("values", []):
        if not isinstance(variable, dict):
            continue

        key = variable.get("key")

        if not key:
            continue

        # Prefer current Postman environment value.
        value = variable.get("value")

        if value is None:
            value = variable.get("initialValue", "")

        variables[key] = "" if value is None else str(value)

    return variables


# ============================================================
# RECURSIVE COLLECTION REQUESTS
# ============================================================

def collect_requests(items, folder=""):
    requests = []

    for item in items:

        if not isinstance(item, dict):
            continue

        name = item.get("name", "Unnamed")

        # Folder
        if "item" in item:

            folder_name = (
                f"{folder} / {name}"
                if folder
                else name
            )

            requests.extend(
                collect_requests(
                    item.get("item", []),
                    folder_name,
                )
            )

        # Request
        elif "request" in item:

            request_name = (
                f"{folder} / {name}"
                if folder
                else name
            )

            requests.append(
                {
                    "name": request_name,
                    "item": item,
                }
            )

    return requests


# ============================================================
# POSTMAN URL
# ============================================================

def get_postman_url(url):

    if isinstance(url, str):
        return url

    if not isinstance(url, dict):
        return ""

    raw = url.get("raw")

    if raw:
        return raw

    protocol = url.get("protocol", "")

    host = url.get("host", [])

    path = url.get("path", [])

    if isinstance(host, list):
        host = ".".join(str(x) for x in host)

    if isinstance(path, list):
        path = "/".join(str(x) for x in path)

    result = ""

    if protocol:
        result += protocol + "://"

    result += str(host)

    if path:
        if not str(path).startswith("/"):
            result += "/"

        result += str(path)

    return result


# ============================================================
# URL SPLITTING
# ============================================================

def split_url(raw_url):
    """
    Converts:

        https://{{host-ext}}/api/customer?id={{id}}

    into:

        protocol = https
        domain   = ${host-ext}
        path     = /api/customer
        query    = id=${id}
    """

    raw_url = convert_variables(raw_url)

    # urlparse does not understand ${host-ext} as a hostname
    # problematically, so handle JMeter variable hosts.
    match = re.match(
        r"^([a-zA-Z][a-zA-Z0-9+.-]*)://([^/]+)(.*)$",
        raw_url,
    )

    if not match:
        return "", "", raw_url, []

    protocol = match.group(1)

    domain = match.group(2)

    remainder = match.group(3)

    if "?" in remainder:
        path, query_string = remainder.split("?", 1)
    else:
        path = remainder
        query_string = ""

    query = parse_qsl(
        query_string,
        keep_blank_values=True,
    )

    return (
        protocol,
        domain,
        path or "/",
        query,
    )


# ============================================================
# HEADERS
# ============================================================

def get_headers(request):
    """
    Convert enabled Postman headers to JMeter headers.

    Auth0-TOKEN is special:
      Postman: Bearer {{Auth0-TOKEN}}
      JMeter : Bearer ${__P(AUTH0_TOKEN)}

    The token is obtained once by the setUp Thread Group and stored
    as the global JMeter property AUTH0_TOKEN.
    """

    headers = []

    for header in request.get("header", []):

        if not isinstance(header, dict):
            continue

        if header.get("disabled") is True:
            continue

        key = header.get("key")

        if not key:
            continue

        value = header.get("value", "")

        converted_key = convert_variables(key)
        converted_value = convert_variables(value)

        converted_value = converted_value.replace(
            "${Auth0-TOKEN}",
            "${__P(AUTH0_TOKEN)}",
        )

        headers.append(
            (
                converted_key,
                converted_value,
            )
        )

    return headers


# ============================================================
# HEADER MANAGER
# ============================================================

def create_header_manager(headers):

    manager = ET.Element(
        "HeaderManager",
        {
            "guiclass": "HeaderPanel",
            "testclass": "HeaderManager",
            "testname": "HTTP Headers",
            "enabled": "true",
        },
    )

    collection = collection_prop(
        "HeaderManager.headers"
    )

    for index, (name, value) in enumerate(headers):

        header = ET.SubElement(
            collection,
            "elementProp",
            {
                "name": str(index),
                "elementType": "Header",
            },
        )

        header.append(
            string_prop(
                "Header.name",
                name,
            )
        )

        header.append(
            string_prop(
                "Header.value",
                value,
            )
        )

    manager.append(collection)

    return manager


# ============================================================
# QUERY PARAMETERS
# ============================================================

def create_query_arguments(query_parameters):

    arguments, collection = (
        create_http_arguments_container()
    )

    for index, (name, value) in enumerate(
        query_parameters
    ):

        argument = ET.SubElement(
            collection,
            "elementProp",
            {
                "name": str(index),
                "elementType": "HTTPArgument",
            },
        )

        argument.append(
            bool_prop(
                "HTTPArgument.always_encode",
                True,
            )
        )

        argument.append(
            string_prop(
                "Argument.name",
                convert_variables(name),
            )
        )

        argument.append(
            string_prop(
                "Argument.value",
                convert_variables(value),
            )
        )

        argument.append(
            string_prop(
                "Argument.metadata",
                "=",
            )
        )

        argument.append(
            bool_prop(
                "HTTPArgument.use_equals",
                True,
            )
        )

    return arguments


# ============================================================
# POSTMAN QUERY OBJECT
# ============================================================

def get_structured_query(url):

    if not isinstance(url, dict):
        return []

    query = []

    for item in url.get("query", []):

        if not isinstance(item, dict):
            continue

        if item.get("disabled") is True:
            continue

        key = item.get("key", "")

        value = item.get("value", "")

        query.append(
            (
                key,
                value,
            )
        )

    return query


# ============================================================
# REQUEST BODY
# ============================================================

def get_request_body(request):

    body = request.get("body")

    if not body:
        return None, False

    mode = body.get("mode")

    # --------------------------------------------------------
    # RAW
    # --------------------------------------------------------

    if mode == "raw":

        raw = body.get("raw", "")

        return convert_variables(raw), True

    # --------------------------------------------------------
    # URL ENCODED
    # --------------------------------------------------------

    if mode == "urlencoded":

        values = []

        for item in body.get("urlencoded", []):

            if not isinstance(item, dict):
                continue

            if item.get("disabled") is True:
                continue

            key = item.get("key", "")

            value = item.get("value", "")

            values.append(
                f"{convert_variables(key)}="
                f"{convert_variables(value)}"
            )

        return "&".join(values), True

    # --------------------------------------------------------
    # FORM DATA
    # --------------------------------------------------------

    if mode == "formdata":

        values = []

        for item in body.get("formdata", []):

            if not isinstance(item, dict):
                continue

            if item.get("disabled") is True:
                continue

            # File uploads require files to exist inside
            # the Fargate container.
            if item.get("type") == "file":
                continue

            key = item.get("key", "")

            value = item.get("value", "")

            values.append(
                f"{convert_variables(key)}="
                f"{convert_variables(value)}"
            )

        return "&".join(values), True

    # --------------------------------------------------------
    # GRAPHQL
    # --------------------------------------------------------

    if mode == "graphql":

        graphql = body.get("graphql", {})

        query = graphql.get("query", "")

        variables = graphql.get("variables", "")

        payload = {
            "query": query,
            "variables": variables,
        }

        return (
            json.dumps(payload),
            True,
        )

    # --------------------------------------------------------
    # FILE
    # --------------------------------------------------------

    if mode == "file":

        log(
            "WARNING: Postman file upload detected. "
            "File upload is not automatically converted."
        )

        return None, False

    return None, False


# ============================================================
# REQUEST BODY MODE
# ============================================================

def get_body_mode(request):
    body = request.get("body")

    if not isinstance(body, dict):
        return ""

    return str(body.get("mode", "")).lower()


def get_urlencoded_items(request):
    body = request.get("body")

    if not isinstance(body, dict):
        return []

    if body.get("mode") != "urlencoded":
        return []

    values = []

    for item in body.get("urlencoded", []):

        if not isinstance(item, dict):
            continue

        if item.get("disabled") is True:
            continue

        values.append(
            (
                item.get("key", ""),
                item.get("value", ""),
            )
        )

    return values


def create_urlencoded_arguments(items):
    """
    Create form parameters as real JMeter HTTPArguments.

    This is required for application/x-www-form-urlencoded requests,
    including the Auth0 client_credentials token request.
    """

    arguments, collection = (
        create_http_arguments_container()
    )

    for index, (name, value) in enumerate(items):

        argument = ET.SubElement(
            collection,
            "elementProp",
            {
                "name": str(index),
                "elementType": "HTTPArgument",
            },
        )

        argument.append(
            bool_prop(
                "HTTPArgument.always_encode",
                True,
            )
        )

        argument.append(
            string_prop(
                "Argument.name",
                convert_variables(name),
            )
        )

        argument.append(
            string_prop(
                "Argument.value",
                convert_variables(value),
            )
        )

        argument.append(
            string_prop(
                "Argument.metadata",
                "=",
            )
        )

        argument.append(
            bool_prop(
                "HTTPArgument.use_equals",
                True,
            )
        )

    return arguments


# ============================================================
# AUTH0 HELPERS
# ============================================================

def is_auth0_request(request_item):
    name = str(
        request_item.get(
            "name",
            "",
        )
    ).strip().lower()

    return name.endswith(
        "[auth0] token request"
    ) or name == "[auth0] token request"


def create_auth0_token_postprocessor():
    """
    Parse the Auth0 response directly with Groovy.

    This replaces the separate JSON Extractor + publisher chain.
    It preserves the original HTTP response code/message and avoids
    turning an Auth0 problem into a misleading Java exception.
    """

    processor = ET.Element(
        "JSR223PostProcessor",
        {
            "guiclass": "TestBeanGUI",
            "testclass": "JSR223PostProcessor",
            "testname": "Extract and Publish Auth0 Token",
            "enabled": "true",
        },
    )

    processor.append(string_prop("scriptLanguage", "groovy"))
    processor.append(string_prop("parameters", ""))
    processor.append(string_prop("filename", ""))
    processor.append(string_prop("cacheKey", "true"))

    groovy_script = r"""import groovy.json.JsonSlurper

if (prev == null) {
    log.error('Auth0 post-processor did not receive a SampleResult')
    return
}

def responseCode = prev.getResponseCode()
def responseMessage = prev.getResponseMessage()
def responseBody = prev.getResponseDataAsString()

if (responseBody == null) {
    responseBody = ''
}

if (!prev.isSuccessful()) {
    log.error('Auth0 HTTP request failed. code=' + responseCode +
              ', message=' + responseMessage)
    return
}

try {
    def json = new JsonSlurper().parseText(responseBody)
    def token = json?.access_token

    if (token == null || token.toString().trim().isEmpty()) {
        prev.setSuccessful(false)
        prev.setResponseMessage(
            'Auth0 HTTP ' + responseCode +
            ' succeeded but access_token was missing from the JSON response'
        )
        log.error('Auth0 response did not contain access_token')
        return
    }

    vars.put('Auth0-TOKEN', token.toString())
    props.put('AUTH0_TOKEN', token.toString())

    log.info('Auth0 token extracted and published successfully')

} catch (Exception ex) {
    prev.setSuccessful(false)
    prev.setResponseMessage(
        'Auth0 HTTP ' + responseCode +
        ' returned a response that could not be parsed as token JSON: ' +
        ex.getClass().getSimpleName()
    )
    log.error('Unable to parse Auth0 token response', ex)
}
"""

    processor.append(string_prop("script", groovy_script.strip()))
    return processor

# ============================================================
# HTTP SAMPLER
# ============================================================

def create_http_sampler(
    request_item,
    sampler_number,
):

    item = request_item["item"]

    request = item.get(
        "request",
        {},
    )

    name = request_item["name"]

    method = str(
        request.get(
            "method",
            "GET",
        )
    ).upper()

    url_object = request.get(
        "url",
        "",
    )

    raw_url = get_postman_url(
        url_object
    )

    protocol, domain, path, raw_query = split_url(
        raw_url
    )

    structured_query = get_structured_query(
        url_object
    )

    if structured_query:
        query_parameters = structured_query
    else:
        query_parameters = raw_query

    sampler = ET.Element(
        "HTTPSamplerProxy",
        {
            "guiclass": "HttpTestSampleGui",
            "testclass": "HTTPSamplerProxy",
            "testname": name,
            "enabled": "true",
        },
    )

    sampler.append(
        string_prop(
            "HTTPSampler.domain",
            domain,
        )
    )

    sampler.append(
        string_prop(
            "HTTPSampler.port",
            "",
        )
    )

    sampler.append(
        string_prop(
            "HTTPSampler.protocol",
            protocol,
        )
    )

    sampler.append(
        string_prop(
            "HTTPSampler.contentEncoding",
            "UTF-8",
        )
    )

    sampler.append(
        string_prop(
            "HTTPSampler.path",
            convert_variables(path),
        )
    )

    sampler.append(
        string_prop(
            "HTTPSampler.method",
            method,
        )
    )

    sampler.append(
        bool_prop(
            "HTTPSampler.follow_redirects",
            True,
        )
    )

    sampler.append(
        bool_prop(
            "HTTPSampler.auto_redirects",
            False,
        )
    )

    sampler.append(
        bool_prop(
            "HTTPSampler.use_keepalive",
            True,
        )
    )

    sampler.append(
        bool_prop(
            "HTTPSampler.DO_MULTIPART_POST",
            False,
        )
    )

    sampler.append(
        string_prop(
            "HTTPSampler.embedded_resources",
            "",
        )
    )

    sampler.append(
        bool_prop(
            "HTTPSampler.image_parser",
            False,
        )
    )

    body_mode = get_body_mode(
        request
    )

    # --------------------------------------------------------
    # x-www-form-urlencoded
    # --------------------------------------------------------

    if body_mode == "urlencoded":

        sampler.append(
            create_urlencoded_arguments(
                get_urlencoded_items(
                    request
                )
            )
        )

        sampler.append(
            bool_prop(
                "HTTPSampler.postBodyRaw",
                False,
            )
        )

    # --------------------------------------------------------
    # Other bodies: raw / GraphQL / simplified formdata
    # --------------------------------------------------------

    else:

        body, has_body = get_request_body(
            request
        )

        if has_body and body is not None:

            arguments, argument_collection = (
                create_http_arguments_container()
            )

            argument = ET.SubElement(
                argument_collection,
                "elementProp",
                {
                    "name": "",
                    "elementType": "HTTPArgument",
                },
            )

            argument.append(
                bool_prop(
                    "HTTPArgument.always_encode",
                    False,
                )
            )

            argument.append(
                string_prop(
                    "Argument.name",
                    "",
                )
            )

            argument.append(
                string_prop(
                    "Argument.value",
                    body,
                )
            )

            argument.append(
                string_prop(
                    "Argument.metadata",
                    "=",
                )
            )

            argument.append(
                bool_prop(
                    "HTTPArgument.use_equals",
                    True,
                )
            )

            sampler.append(
                arguments
            )

            sampler.append(
                bool_prop(
                    "HTTPSampler.postBodyRaw",
                    True,
                )
            )

        else:

            sampler.append(
                create_query_arguments(
                    query_parameters
                )
            )

            sampler.append(
                bool_prop(
                    "HTTPSampler.postBodyRaw",
                    False,
                )
            )

    return sampler




# ============================================================
# AUTH0 TOKEN FILE REFRESH + ERROR RESPONSE CAPTURE
# ============================================================

def headers_use_auth0_token(headers):
    for _, value in headers:
        if (
            "AUTH0_TOKEN" in str(value)
            or "Auth0-TOKEN" in str(value)
        ):
            return True

    return False


def create_auth0_token_file_preprocessor():
    processor = ET.Element(
        "JSR223PreProcessor",
        {
            "guiclass": "TestBeanGUI",
            "testclass": "JSR223PreProcessor",
            "testname": "Refresh Auth0 Token From File",
            "enabled": "true",
        },
    )

    processor.append(string_prop("scriptLanguage", "groovy"))
    processor.append(string_prop("parameters", ""))
    processor.append(string_prop("filename", ""))
    processor.append(string_prop("cacheKey", "true"))

    groovy_script = r"""
def now = System.currentTimeMillis()
def lastCheck = (props.get('AUTH0_TOKEN_FILE_LAST_CHECK') ?: '0') as long

if ((now - lastCheck) >= 5000L) {

    synchronized (props) {

        now = System.currentTimeMillis()
        lastCheck = (props.get('AUTH0_TOKEN_FILE_LAST_CHECK') ?: '0') as long

        if ((now - lastCheck) >= 5000L) {

            def tokenFile = new File('/test/input/auth0.token')

            if (tokenFile.exists()) {

                def fileMtime = tokenFile.lastModified()
                def loadedMtime = (props.get('AUTH0_TOKEN_FILE_MTIME') ?: '0') as long

                if (fileMtime != loadedMtime) {

                    def newToken = tokenFile.getText('UTF-8').trim()

                    if (!newToken.isEmpty()) {
                        props.put('AUTH0_TOKEN', newToken)
                        props.put('AUTH0_TOKEN_FILE_MTIME', fileMtime.toString())

                        log.info(
                            'Auth0 token property refreshed from runtime token file'
                        )
                    }
                }
            }

            props.put(
                'AUTH0_TOKEN_FILE_LAST_CHECK',
                now.toString()
            )
        }
    }
}
"""

    processor.append(
        string_prop(
            "script",
            groovy_script.strip(),
        )
    )

    return processor


def create_error_response_capture_postprocessor():
    processor = ET.Element(
        "JSR223PostProcessor",
        {
            "guiclass": "TestBeanGUI",
            "testclass": "JSR223PostProcessor",
            "testname": "Capture Failed Response Body",
            "enabled": "true",
        },
    )

    processor.append(string_prop("scriptLanguage", "groovy"))
    processor.append(string_prop("parameters", ""))
    processor.append(string_prop("filename", ""))
    processor.append(string_prop("cacheKey", "true"))

    groovy_script = r"""
import groovy.json.JsonOutput

if (
    prev != null &&
    prev.getResponseCode() != '429'
) {

    def responseBody = prev.getResponseDataAsString()

    if (responseBody == null) {
        responseBody = ''
    }

    def maxChars = 2048

    if (responseBody.length() > maxChars) {
        responseBody = responseBody.substring(0, maxChars) +
            '\n...[truncated at 8000 characters]'
    }

    def event = [
        timestamp       : System.currentTimeMillis(),
        sampler         : prev.getSampleLabel(),
        responseCode    : prev.getResponseCode(),
        responseMessage : prev.getResponseMessage(),
        successful      : prev.isSuccessful(),
        responseBody    : responseBody,
        elapsedMs       : prev.getTime(),
        latencyMs       : prev.getLatency(),
        connectMs       : prev.getConnectTime(),
        threadName      : prev.getThreadName()
    ]

    def line = JsonOutput.toJson(event) + System.lineSeparator()

    synchronized (props) {

        // Keep response-body capture bounded during high-volume tests.
        // Capture at most 5000 passed/failed response records total.
        // HTTP 429 is intentionally excluded.
        def maxCaptured = 5000L
        def currentCount = (props.get('ERROR_BODY_CAPTURE_COUNT') ?: '0') as long

        if (currentCount < maxCaptured) {

            def outputFile = new File(
                '/test/output/error-responses.jsonl'
            )

            outputFile.parentFile.mkdirs()

            outputFile.withWriterAppend(
                'UTF-8'
            ) { writer ->
                writer.write(line)
            }

            props.put(
                'ERROR_BODY_CAPTURE_COUNT',
                (currentCount + 1L).toString()
            )
        }
    }
}
"""

    processor.append(
        string_prop(
            "script",
            groovy_script.strip(),
        )
    )

    return processor


# ============================================================
# POSTMAN TEST ASSERTIONS
# ============================================================

def get_postman_test_script(item):
    """
    Return the enabled Postman `test` scripts attached to one request.
    """
    scripts = []

    for event in item.get("event", []):
        if not isinstance(event, dict):
            continue

        if event.get("listen") != "test":
            continue

        script = event.get("script", {})
        exec_lines = script.get("exec", [])

        if isinstance(exec_lines, str):
            exec_lines = [exec_lines]

        for line in exec_lines:
            scripts.append(str(line))

    return "\n".join(scripts)


def strip_block_comments(script):
    """
    Remove JavaScript block comments. This prevents commented-out
    Postman assertions (for example response-time checks) from being
    converted into active JMeter checks.
    """
    return re.sub(
        r"/\*.*?\*/",
        "",
        script,
        flags=re.DOTALL,
    )


def extract_postman_expectations(item):
    """
    Extract the Postman assertions used by the supplied collection.

    Supported:
      pm.expect(pm.response.code).to.be.oneOf([200, 400])
      pm.response.to.have.status(400)
      pm.response.to.have.status("Bad Request")
      pm.expect(pm.response.text()).to.include("...")

    The original response is not changed; only JMeter's success flag
    is aligned with the Postman expectations.
    """
    script = strip_block_comments(
        get_postman_test_script(item)
    )

    if not script.strip():
        return None

    status_codes = set()
    status_messages = set()
    body_contains = []

    # oneOf([200, 400])
    for match in re.finditer(
        r"pm\.expect\s*\(\s*pm\.response\.code\s*\)"
        r"\s*\.to\.be\.oneOf\s*\(\s*\[([^\]]+)\]\s*\)",
        script,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        for code in re.findall(r"\b\d{3}\b", match.group(1)):
            status_codes.add(int(code))

    # status(400)
    for match in re.finditer(
        r"pm\.response\.to\.have\.status\s*\(\s*(\d{3})\s*\)",
        script,
        flags=re.IGNORECASE,
    ):
        status_codes.add(int(match.group(1)))

    # status("Bad Request")
    for match in re.finditer(
        r"""pm\.response\.to\.have\.status\s*
            \(\s*(['"])(.*?)\1\s*\)""",
        script,
        flags=re.IGNORECASE | re.DOTALL | re.VERBOSE,
    ):
        status_messages.add(match.group(2))

    # response.text()).to.include("...")
    for match in re.finditer(
        r"""pm\.expect\s*
            \(\s*pm\.response\.text\s*\(\s*\)\s*\)
            \s*\.to\.include\s*
            \(\s*(['"])(.*?)\1\s*\)""",
        script,
        flags=re.IGNORECASE | re.DOTALL | re.VERBOSE,
    ):
        body_contains.append(match.group(2))

    if (
        not status_codes
        and not status_messages
        and not body_contains
    ):
        return None

    return {
        "status_codes": sorted(status_codes),
        "status_messages": sorted(status_messages),
        "body_contains": body_contains,
    }


def groovy_quote(value):
    """
    Return a safe single-quoted Groovy string literal.
    """
    value = str(value)
    value = value.replace("\\", "\\\\")
    value = value.replace("'", "\\'")
    value = value.replace("\r", "\\r")
    value = value.replace("\n", "\\n")
    return "'" + value + "'"


def create_postman_assertion_postprocessor(request_item):
    """
    Create a JSR223 PostProcessor that makes JMeter's sample success
    state match the Postman tests.

    This is important for expected non-2xx responses. For example,
    if Postman accepts HTTP 400, JMeter will mark that 400 as PASS.

    Network/TLS failures remain failures.
    """
    item = request_item["item"]

    expectations = extract_postman_expectations(item)

    if not expectations:
        return None

    codes = expectations["status_codes"]
    messages = expectations["status_messages"]
    body_contains = expectations["body_contains"]

    code_values = ", ".join(
        groovy_quote(str(code))
        for code in codes
    )

    message_values = ", ".join(
        groovy_quote(message)
        for message in messages
    )

    body_values = ", ".join(
        groovy_quote(value)
        for value in body_contains
    )

    script_lines = [
        "def code = prev.getResponseCode() ?: ''",
        "def message = prev.getResponseMessage() ?: ''",
        "def body = prev.getResponseDataAsString() ?: ''",
        "",
        "// Never convert transport/TLS/non-HTTP failures into PASS.",
        "if (code.startsWith('Non HTTP response code')) {",
        "    prev.setSuccessful(false)",
        "    return",
        "}",
        "",
        "def passed = true",
    ]

    if codes:
        script_lines.extend([
            f"def allowedCodes = [{code_values}]",
            "if (!allowedCodes.contains(code)) {",
            "    passed = false",
            "}",
        ])

    if messages:
        script_lines.extend([
            f"def allowedMessages = [{message_values}]",
            "if (!allowedMessages.contains(message)) {",
            "    passed = false",
            "}",
        ])

    if body_contains:
        script_lines.extend([
            f"def requiredBodyParts = [{body_values}]",
            "for (def requiredText : requiredBodyParts) {",
            "    if (!body.contains(requiredText)) {",
            "        passed = false",
            "        break",
            "    }",
            "}",
        ])

    script_lines.extend([
        "",
        "prev.setSuccessful(passed)",
        "",
        "if (!passed) {",
        "    log.warn('Postman expectation failed for sampler: ' + "
        "prev.getSampleLabel() + ', code=' + code + ', message=' + message)",
        "}",
    ])

    processor = ET.Element(
        "JSR223PostProcessor",
        {
            "guiclass": "TestBeanGUI",
            "testclass": "JSR223PostProcessor",
            "testname": "Apply Postman Test Expectations",
            "enabled": "true",
        },
    )

    processor.append(
        string_prop(
            "scriptLanguage",
            "groovy",
        )
    )
    processor.append(
        string_prop(
            "parameters",
            "",
        )
    )
    processor.append(
        string_prop(
            "filename",
            "",
        )
    )
    processor.append(
        string_prop(
            "cacheKey",
            "true",
        )
    )
    processor.append(
        string_prop(
            "script",
            "\n".join(script_lines),
        )
    )

    return processor


# ============================================================
# USER DEFINED VARIABLES
# ============================================================

def create_user_variables(variables):

    arguments = ET.Element(
        "Arguments",
        {
            "guiclass": "ArgumentsPanel",
            "testclass": "Arguments",
            "testname": "Postman Environment Variables",
            "enabled": "true",
        },
    )

    collection = collection_prop(
        "Arguments.arguments"
    )

    for key, value in variables.items():

        argument = ET.SubElement(
            collection,
            "elementProp",
            {
                "name": key,
                "elementType": "Argument",
            },
        )

        argument.append(
            string_prop(
                "Argument.name",
                key,
            )
        )

        argument.append(
            string_prop(
                "Argument.value",
                value,
            )
        )

        argument.append(
            string_prop(
                "Argument.metadata",
                "=",
            )
        )

    arguments.append(collection)

    return arguments


# ============================================================
# TEST PLAN
# ============================================================

def create_test_plan(
    collection,
    environment,
    threads,
    ramp_up,
    duration,
    throughput_rpm,
    use_client_cert,
    client_cert,
    client_key,
):

    root = ET.Element(
        "jmeterTestPlan",
        {
            "version": "1.2",
            "properties": "5.0",
            "jmeter": "5.6.3",
        },
    )

    root_hash_tree = ET.SubElement(
        root,
        "hashTree",
    )

    collection_info = collection.get(
        "info",
        {},
    )

    test_name = collection_info.get(
        "name",
        "Postman JMeter Load Test",
    )

    test_plan = ET.SubElement(
        root_hash_tree,
        "TestPlan",
        {
            "guiclass": "TestPlanGui",
            "testclass": "TestPlan",
            "testname": test_name,
            "enabled": "true",
        },
    )

    test_plan.append(
        string_prop(
            "TestPlan.comments",
            "Generated from Postman Collection",
        )
    )

    test_plan.append(
        bool_prop(
            "TestPlan.functional_mode",
            False,
        )
    )

    test_plan.append(
        bool_prop(
            "TestPlan.serialize_threadgroups",
            False,
        )
    )

    test_plan.append(
        string_prop(
            "TestPlan.user_define_classpath",
            "",
        )
    )

    test_plan_hash_tree = ET.SubElement(
        root_hash_tree,
        "hashTree",
    )

    # ========================================================
    # VARIABLES
    # ========================================================

    variables = {}

    variables.update(
        get_collection_variables(
            collection
        )
    )

    variables.update(
        get_environment_variables(
            environment
        )
    )

    variables["THREADS"] = str(
        threads
    )

    variables["RAMP_UP"] = str(
        ramp_up
    )

    variables["DURATION"] = str(
        duration
    )

    variables["THROUGHPUT_RPM"] = str(
        throughput_rpm
    )

    variables["USE_CLIENT_CERT"] = str(
        use_client_cert
    )

    if client_cert:
        variables["CLIENT_CERT"] = client_cert

    if client_key:
        variables["CLIENT_KEY"] = client_key

    test_plan_hash_tree.append(
        create_user_variables(
            variables
        )
    )

    ET.SubElement(
        test_plan_hash_tree,
        "hashTree",
    )

    # ========================================================
    # COLLECT + SEPARATE REQUESTS
    # ========================================================

    requests = collect_requests(
        collection.get(
            "item",
            [],
        )
    )

    if not requests:
        fail(
            "No Postman requests were found."
        )

    auth0_requests = []
    load_requests = []

    for request_item in requests:

        if is_auth0_request(
            request_item
        ):
            auth0_requests.append(
                request_item
            )
        else:
            load_requests.append(
                request_item
            )

    log(
        f"Found {len(requests)} Postman request(s)"
    )

    log(
        f"Auth0 setup request(s): {len(auth0_requests)}"
    )

    log(
        f"Load-test request(s): {len(load_requests)}"
    )

    if len(auth0_requests) > 1:
        fail(
            "More than one [Auth0] token request was found. "
            "The converter expects one Auth0 setup request."
        )

    # ========================================================
    # AUTH0 SETUP THREAD GROUP
    #
    # When EXTERNAL_AUTH0_TOKEN=true, entrypoint.sh has already
    # called Auth0 outside JMeter. This is required when the
    # JMeter JVM uses a client-certificate keystore for API
    # requests: Auth0 must not inherit that mTLS configuration.
    # ========================================================

    external_auth0_token = (
        os.environ.get("EXTERNAL_AUTH0_TOKEN", "false")
        .strip()
        .lower()
        == "true"
    )

    if external_auth0_token and auth0_requests:
        log(
            "Auth0 token was acquired by entrypoint.sh; "
            "Auth0 sampler will not be added to the JMX."
        )

    if auth0_requests and not external_auth0_token:

        setup_thread_group = ET.SubElement(
            test_plan_hash_tree,
            "SetupThreadGroup",
            {
                "guiclass": "SetupThreadGroupGui",
                "testclass": "SetupThreadGroup",
                "testname": "Auth0 Setup",
                "enabled": "true",
            },
        )

        setup_thread_group.append(
            string_prop(
                "ThreadGroup.on_sample_error",
                "stoptest",
            )
        )

        setup_thread_group.append(
            string_prop(
                "ThreadGroup.num_threads",
                "1",
            )
        )

        setup_thread_group.append(
            string_prop(
                "ThreadGroup.ramp_time",
                "1",
            )
        )

        setup_thread_group.append(
            bool_prop(
                "ThreadGroup.scheduler",
                False,
            )
        )

        setup_thread_group.append(
            string_prop(
                "ThreadGroup.duration",
                "",
            )
        )

        setup_thread_group.append(
            string_prop(
                "ThreadGroup.delay",
                "",
            )
        )

        setup_thread_group.append(
            bool_prop(
                "ThreadGroup.same_user_on_next_iteration",
                True,
            )
        )

        setup_loop = ET.SubElement(
            setup_thread_group,
            "elementProp",
            {
                "name": "ThreadGroup.main_controller",
                "elementType": "LoopController",
                "guiclass": "LoopControlPanel",
                "testclass": "LoopController",
                "testname": "Auth0 Setup Loop",
                "enabled": "true",
            },
        )

        setup_loop.append(
            bool_prop(
                "LoopController.continue_forever",
                False,
            )
        )

        setup_loop.append(
            string_prop(
                "LoopController.loops",
                "1",
            )
        )

        setup_hash_tree = ET.SubElement(
            test_plan_hash_tree,
            "hashTree",
        )

        auth0_item = auth0_requests[0]

        auth0_request = auth0_item[
            "item"
        ].get(
            "request",
            {},
        )

        auth0_sampler = create_http_sampler(
            auth0_item,
            1,
        )

        setup_hash_tree.append(
            auth0_sampler
        )

        auth0_sampler_tree = ET.SubElement(
            setup_hash_tree,
            "hashTree",
        )

        auth0_headers = get_headers(
            auth0_request
        )

        if auth0_headers:

            auth0_sampler_tree.append(
                create_header_manager(
                    auth0_headers
                )
            )

            ET.SubElement(
                auth0_sampler_tree,
                "hashTree",
            )

        auth0_sampler_tree.append(
            create_auth0_token_postprocessor()
        )

        ET.SubElement(
            auth0_sampler_tree,
            "hashTree",
        )

    # ========================================================
    # MAIN LOAD THREAD GROUP
    # ========================================================

    if not load_requests:
        fail(
            "No load-test requests remain after separating Auth0."
        )

    thread_group = ET.SubElement(
        test_plan_hash_tree,
        "ThreadGroup",
        {
            "guiclass": "ThreadGroupGui",
            "testclass": "ThreadGroup",
            "testname": "Postman Load Test",
            "enabled": "true",
        },
    )

    thread_group.append(
        string_prop(
            "ThreadGroup.on_sample_error",
            "continue",
        )
    )

    thread_group.append(
        string_prop(
            "ThreadGroup.num_threads",
            str(threads),
        )
    )

    thread_group.append(
        string_prop(
            "ThreadGroup.ramp_time",
            str(ramp_up),
        )
    )

    thread_group.append(
        bool_prop(
            "ThreadGroup.scheduler",
            True,
        )
    )

    thread_group.append(
        string_prop(
            "ThreadGroup.duration",
            str(duration),
        )
    )

    thread_group.append(
        string_prop(
            "ThreadGroup.delay",
            "",
        )
    )

    thread_group.append(
        bool_prop(
            "ThreadGroup.same_user_on_next_iteration",
            True,
        )
    )

    loop_controller = ET.SubElement(
        thread_group,
        "elementProp",
        {
            "name": "ThreadGroup.main_controller",
            "elementType": "LoopController",
            "guiclass": "LoopControlPanel",
            "testclass": "LoopController",
            "testname": "Execute Postman Collection",
            "enabled": "true",
        },
    )

    loop_controller.append(
        bool_prop(
            "LoopController.continue_forever",
            True,
        )
    )

    loop_controller.append(
        string_prop(
            "LoopController.loops",
            "-1",
        )
    )

    thread_group_hash_tree = ET.SubElement(
        test_plan_hash_tree,
        "hashTree",
    )

    # ========================================================
    # CONSTANT THROUGHPUT TIMER
    #
    # THROUGHPUT_RPM is TOTAL request throughput per minute for this
    # Thread Group, not per thread.
    #
    # 0 means unlimited / no timer.
    # ========================================================

    if throughput_rpm > 0:

        thread_group_hash_tree.append(
            create_constant_throughput_timer(
                throughput_rpm
            )
        )

        ET.SubElement(
            thread_group_hash_tree,
            "hashTree",
        )

        log(
            "Constant Throughput Timer enabled: "
            f"{throughput_rpm:g} requests/minute total"
        )

    else:

        log(
            "Constant Throughput Timer disabled "
            "(THROUGHPUT_RPM=0)"
        )

    # ========================================================
    # LOAD REQUESTS
    #
    # PASS / FAIL POLICY
    # ------------------
    # Postman expectations are ignored.
    # JMeter's native HTTP result determines success:
    #
    #   2xx / 3xx -> PASS
    #   4xx / 5xx -> FAIL
    #   network / TLS / non-HTTP errors -> FAIL
    #
    # result.jtl's `success` value is used by the ECS log and
    # final pass/fail report, so the report now depends only
    # on the actual response.
    # ========================================================

    log(
        "Response-based pass/fail enabled: "
        "2xx/3xx=PASS, 4xx/5xx=FAIL; "
        "Postman expectations are ignored."
    )

    for index, request_item in enumerate(
        load_requests,
        start=1,
    ):

        item = request_item["item"]

        request = item.get(
            "request",
            {},
        )

        sampler = create_http_sampler(
            request_item,
            index,
        )

        thread_group_hash_tree.append(
            sampler
        )

        sampler_hash_tree = ET.SubElement(
            thread_group_hash_tree,
            "hashTree",
        )

        headers = get_headers(
            request
        )

        if headers_use_auth0_token(
            headers
        ):

            sampler_hash_tree.append(
                create_auth0_token_file_preprocessor()
            )

            ET.SubElement(
                sampler_hash_tree,
                "hashTree",
            )

        if headers:

            sampler_hash_tree.append(
                create_header_manager(
                    headers
                )
            )

            ET.SubElement(
                sampler_hash_tree,
                "hashTree",
            )

        sampler_hash_tree.append(
            create_error_response_capture_postprocessor()
        )

        ET.SubElement(
            sampler_hash_tree,
            "hashTree",
        )


    return root


# ============================================================
# XML INDENT
# ============================================================

def indent_xml(element, level=0):

    indent = "\n" + ("  " * level)

    if len(element):

        if not element.text or not element.text.strip():
            element.text = indent + "  "

        for child in element:
            indent_xml(
                child,
                level + 1,
            )

        if (
            not element[-1].tail
            or not element[-1].tail.strip()
        ):
            element[-1].tail = indent

    if level > 0:

        if (
            not element.tail
            or not element.tail.strip()
        ):
            element.tail = indent


# ============================================================
# ARGUMENTS
# ============================================================

def parse_arguments():

    parser = argparse.ArgumentParser(
        description=(
            "Convert Postman Collection to "
            "JMeter JMX test plan"
        )
    )

    parser.add_argument(
        "--collection",
        required=True,
    )

    parser.add_argument(
        "--environment",
        required=True,
    )

    parser.add_argument(
        "--output",
        required=True,
    )

    parser.add_argument(
        "--threads",
        required=True,
        type=int,
    )

    parser.add_argument(
        "--ramp-up",
        required=True,
        type=int,
    )

    parser.add_argument(
        "--duration",
        required=True,
        type=int,
    )

    parser.add_argument(
        "--throughput-rpm",
        required=False,
        type=float,
        default=0.0,
        help=(
            "Target TOTAL requests per second for the main "
            "Thread Group. Use 0 for unlimited."
        ),
    )

    parser.add_argument(
        "--use-client-cert",
        required=True,
        choices=[
            "true",
            "false",
        ],
    )

    parser.add_argument(
        "--client-cert",
        required=False,
        default="",
    )

    parser.add_argument(
        "--client-key",
        required=False,
        default="",
    )

    return parser.parse_args()


# ============================================================
# MAIN
# ============================================================

def main():

    args = parse_arguments()

    # --------------------------------------------------------
    # Validate arguments
    # --------------------------------------------------------

    if args.threads <= 0:
        fail(
            "--threads must be greater than 0"
        )

    if args.ramp_up < 0:
        fail(
            "--ramp-up cannot be negative"
        )

    if args.duration <= 0:
        fail(
            "--duration must be greater than 0"
        )

    if args.throughput_rpm < 0:
        fail(
            "--throughput-rpm must be 0 or greater"
        )

    # --------------------------------------------------------
    # Load Postman files
    # --------------------------------------------------------

    log("Loading Postman collection")

    collection = load_json(
        args.collection
    )

    log("Loading Postman environment")

    environment = load_json(
        args.environment
    )

    # --------------------------------------------------------
    # Validate
    # --------------------------------------------------------

    if not isinstance(collection, dict):
        fail(
            "Postman collection is not a JSON object"
        )

    if not isinstance(environment, dict):
        fail(
            "Postman environment is not a JSON object"
        )

    if not collection.get("item"):
        fail(
            "Postman collection contains no requests"
        )

    # --------------------------------------------------------
    # Certificate information
    # --------------------------------------------------------

    use_client_cert = (
        args.use_client_cert == "true"
    )

    if use_client_cert:

        if not args.client_cert:
            fail(
                "Client certificate path was not provided"
            )

        if not args.client_key:
            fail(
                "Client private key path was not provided"
            )

        log(
            f"Client certificate: {args.client_cert}"
        )

        log(
            "Client private key: configured"
        )

    else:

        log(
            "Client certificate: disabled"
        )

    # --------------------------------------------------------
    # Generate JMX
    # --------------------------------------------------------

    log("Generating JMeter test plan")

    log(f"Threads : {args.threads}")
    log(f"Ramp-up : {args.ramp_up}s")
    log(f"Duration: {args.duration}s")

    if args.throughput_rpm > 0:
        log(
            f"Throughput: {args.throughput_rpm:g} requests/minute total"
        )
    else:
        log("Throughput: unlimited")

    root = create_test_plan(
        collection=collection,
        environment=environment,
        threads=args.threads,
        ramp_up=args.ramp_up,
        duration=args.duration,
        throughput_rpm=args.throughput_rpm,
        use_client_cert=use_client_cert,
        client_cert=args.client_cert,
        client_key=args.client_key,
    )

    # --------------------------------------------------------
    # Output
    # --------------------------------------------------------

    output = Path(args.output)

    output.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    indent_xml(root)

    tree = ET.ElementTree(root)

    tree.write(
        output,
        encoding="UTF-8",
        xml_declaration=True,
    )

    # --------------------------------------------------------
    # Verify
    # --------------------------------------------------------

    if not output.exists():
        fail(
            "JMX file was not generated"
        )

    if output.stat().st_size == 0:
        fail(
            "Generated JMX file is empty"
        )

    log(
        f"JMeter JMX generated successfully: {output}"
    )

    log(
        f"JMX size: {output.stat().st_size} bytes"
    )


if __name__ == "__main__":
    main()