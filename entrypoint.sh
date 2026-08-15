#!/bin/bash
set -uo pipefail

section() {
    echo ""
    echo "============================================================"
    echo "$1"
    echo "============================================================"
}

log()  { echo "[INFO] $1"; }
warn() { echo "[WARN] $1"; }
fail() { echo "[ERROR] $1"; exit 1; }

THREADS="${THREADS:-1}"
RAMP_UP="${RAMP_UP:-1}"
DURATION="${DURATION:-20}"
THROUGHPUT_RPM="${THROUGHPUT_RPM:-0}"
USE_CLIENT_CERT="${USE_CLIENT_CERT:-false}"

HOST_EXT="${HOST_EXT:-}"
HOST_INT="${HOST_INT:-}"

POSTMAN_COLLECTION="${POSTMAN_COLLECTION:-collection.json}"
POSTMAN_ENVIRONMENT="${POSTMAN_ENVIRONMENT:-environment.json}"

CLIENT_CERT="${CLIENT_CERT:-client.crt}"
CLIENT_KEY="${CLIENT_KEY:-client.key}"

S3_INPUT_URI="${S3_INPUT_URI:-}"
S3_RESULT_URI="${S3_RESULT_URI:-}"

WORK_DIR="/test"
INPUT_DIR="${WORK_DIR}/input"
OUTPUT_DIR="${WORK_DIR}/output"
REPORT_DIR="${OUTPUT_DIR}/report"

COLLECTION_FILE="${INPUT_DIR}/${POSTMAN_COLLECTION}"
ENVIRONMENT_FILE="${INPUT_DIR}/${POSTMAN_ENVIRONMENT}"

CERT_FILE="${INPUT_DIR}/${CLIENT_CERT}"
KEY_FILE="${INPUT_DIR}/${CLIENT_KEY}"
PKCS12_FILE="${INPUT_DIR}/client.p12"

JMX_FILE="${WORK_DIR}/load-test.jmx"
RESULT_FILE="${OUTPUT_DIR}/result.jtl"
JMETER_LOG="${OUTPUT_DIR}/jmeter.log"

# Non-empty PKCS12 password is intentional. The previous empty-password
# keystore caused JMeter to report:
# "No certificate chain found for alias jmeter-client".
PKCS12_PASSWORD="jmeter-runtime"

AUTH0_TOKEN_FILE="${INPUT_DIR}/auth0.token"

section "Starting JMeter EC2 Load Test"

echo "THREADS             : ${THREADS}"
echo "RAMP_UP             : ${RAMP_UP}"
echo "DURATION            : ${DURATION}"
echo "THROUGHPUT_RPM      : ${THROUGHPUT_RPM} (requests/minute; 0 = unlimited)"
echo "USE_CLIENT_CERT     : ${USE_CLIENT_CERT}"
echo "HOST_EXT            : ${HOST_EXT}"
echo "HOST_INT            : ${HOST_INT}"
echo "S3_INPUT_URI        : ${S3_INPUT_URI}"
echo "S3_RESULT_URI       : ${S3_RESULT_URI}"

section "Validating Runtime Configuration"

[ -n "${S3_INPUT_URI}" ] || fail "S3_INPUT_URI is empty."
[ -n "${S3_RESULT_URI}" ] || fail "S3_RESULT_URI is empty."

[[ "${THREADS}" =~ ^[0-9]+$ ]] || fail "THREADS must be an integer."
[[ "${RAMP_UP}" =~ ^[0-9]+$ ]] || fail "RAMP_UP must be an integer."
[[ "${DURATION}" =~ ^[0-9]+$ ]] || fail "DURATION must be an integer."
[[ "${THROUGHPUT_RPM}" =~ ^[0-9]+([.][0-9]+)?$ ]] || fail "THROUGHPUT_RPM must be 0 or a positive number."

[ "${THREADS}" -gt 0 ] || fail "THREADS must be greater than 0."
[ "${DURATION}" -gt 0 ] || fail "DURATION must be greater than 0."

if [ "${USE_CLIENT_CERT}" != "true" ] && [ "${USE_CLIENT_CERT}" != "false" ]; then
    fail "USE_CLIENT_CERT must be true or false."
fi

section "Preparing Workspace"

rm -rf "${INPUT_DIR}" "${OUTPUT_DIR}" "${JMX_FILE}"
mkdir -p "${INPUT_DIR}" "${OUTPUT_DIR}" "${REPORT_DIR}"

section "Downloading Postman Collection"

aws s3 cp \
    "${S3_INPUT_URI}/${POSTMAN_COLLECTION}" \
    "${COLLECTION_FILE}" \
    || fail "Failed to download Postman collection."

section "Downloading Postman Environment"

aws s3 cp \
    "${S3_INPUT_URI}/${POSTMAN_ENVIRONMENT}" \
    "${ENVIRONMENT_FILE}" \
    || fail "Failed to download Postman environment."

section "Validating Postman Files"

python3 -m json.tool "${COLLECTION_FILE}" >/dev/null 2>&1 \
    || fail "Postman collection JSON is invalid."

python3 -m json.tool "${ENVIRONMENT_FILE}" >/dev/null 2>&1 \
    || fail "Postman environment JSON is invalid."

log "Postman JSON files are valid."

if [ "${USE_CLIENT_CERT}" = "true" ]; then

    section "Downloading and Validating Client Certificate"

    aws s3 cp \
        "${S3_INPUT_URI}/${CLIENT_CERT}" \
        "${CERT_FILE}" \
        || fail "Failed to download client certificate."

    aws s3 cp \
        "${S3_INPUT_URI}/${CLIENT_KEY}" \
        "${KEY_FILE}" \
        || fail "Failed to download client private key."

    chmod 600 "${KEY_FILE}"

    openssl x509 -in "${CERT_FILE}" -noout -subject -issuer -dates \
        || fail "Client certificate is invalid."

    openssl x509 -checkend 0 -noout -in "${CERT_FILE}" \
        || fail "Client certificate has expired."

    openssl pkey -in "${KEY_FILE}" -check -noout \
        || fail "Client private key is invalid."

    CERT_PUBLIC_KEY="$(
        openssl x509 -in "${CERT_FILE}" -pubkey -noout 2>/dev/null \
        | openssl pkey -pubin -outform DER 2>/dev/null \
        | sha256sum | awk '{print $1}'
    )"

    KEY_PUBLIC_KEY="$(
        openssl pkey -in "${KEY_FILE}" -pubout -outform DER 2>/dev/null \
        | sha256sum | awk '{print $1}'
    )"

    [ "${CERT_PUBLIC_KEY}" = "${KEY_PUBLIC_KEY}" ] \
        || fail "Certificate and private key do not match."

    log "Certificate and private key match."

    section "Creating JMeter PKCS12 Keystore"

    openssl pkcs12 \
        -export \
        -in "${CERT_FILE}" \
        -inkey "${KEY_FILE}" \
        -out "${PKCS12_FILE}" \
        -name "jmeter-client" \
        -passout "pass:${PKCS12_PASSWORD}" \
        || fail "Failed to create PKCS12 keystore."

    chmod 600 "${PKCS12_FILE}"

    # Verify that Java sees a PrivateKeyEntry and a certificate chain.
    keytool \
        -list \
        -keystore "${PKCS12_FILE}" \
        -storetype PKCS12 \
        -storepass "${PKCS12_PASSWORD}" \
        >/dev/null \
        || fail "Java cannot read the generated PKCS12 keystore."

    KEYSTORE_DETAILS="$(
        keytool \
            -list \
            -v \
            -keystore "${PKCS12_FILE}" \
            -storetype PKCS12 \
            -storepass "${PKCS12_PASSWORD}" \
            2>/dev/null
    )"

    echo "${KEYSTORE_DETAILS}" \
        | grep -q "Entry type: PrivateKeyEntry" \
        || fail "PKCS12 does not contain a PrivateKeyEntry."

    echo "${KEYSTORE_DETAILS}" \
        | grep -Eq "Certificate chain length: [1-9][0-9]*" \
        || fail "PKCS12 does not contain a certificate chain."

    log "PKCS12 keystore verified successfully."
fi

section "Applying Host Configuration"

python3 - "${ENVIRONMENT_FILE}" "${HOST_EXT}" "${HOST_INT}" <<'PY'
import json
import sys

path, host_ext, host_int = sys.argv[1], sys.argv[2].strip(), sys.argv[3].strip()

with open(path, encoding="utf-8") as f:
    data = json.load(f)

for item in data.get("values", []):
    if item.get("key") == "host-ext" and host_ext:
        item["value"] = host_ext
    elif item.get("key") == "host-int" and host_int:
        item["value"] = host_int

with open(path, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2)

for item in data.get("values", []):
    if item.get("key") in ("host-ext", "host-int"):
        print("[host-config] {} = {}".format(item.get("key"), item.get("value")))
PY

FINAL_HOST_EXT="$(
python3 - "${ENVIRONMENT_FILE}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    data=json.load(f)
for x in data.get("values", []):
    if x.get("key") == "host-ext":
        print(x.get("value",""))
        break
PY
)"

FINAL_HOST_INT="$(
python3 - "${ENVIRONMENT_FILE}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    data=json.load(f)
for x in data.get("values", []):
    if x.get("key") == "host-int":
        print(x.get("value",""))
        break
PY
)"

echo "Final host-ext : ${FINAL_HOST_EXT}"
echo "Final host-int : ${FINAL_HOST_INT}"

section "Acquire Auth0 Token Outside JMeter"

AUTH0_REFRESH_SECONDS=3000
AUTH0_REFRESH_RETRY_SECONDS=60
AUTH0_REFRESH_RETRIES=5
AUTH0_REFRESH_PID=""

python3 /scripts/auth0-token.py \
    --collection "${COLLECTION_FILE}" \
    --environment "${ENVIRONMENT_FILE}" \
    --output "${AUTH0_TOKEN_FILE}"

AUTH0_INITIAL_EXIT_CODE=$?

if [ "${AUTH0_INITIAL_EXIT_CODE}" -eq 0 ]; then

    chmod 600 "${AUTH0_TOKEN_FILE}"

    AUTH0_TOKEN="$(cat "${AUTH0_TOKEN_FILE}")"

    export EXTERNAL_AUTH0_TOKEN="true"

    log "Auth0 token is ready for JMeter."

    (
        while true; do

            sleep "${AUTH0_REFRESH_SECONDS}"

            echo ""
            echo "============================================================"
            echo "Refreshing Auth0 Token (50-minute interval)"
            echo "============================================================"

            refresh_success=false

            for attempt in $(seq 1 "${AUTH0_REFRESH_RETRIES}"); do

                echo "[auth0-refresh] Attempt ${attempt}/${AUTH0_REFRESH_RETRIES}"

                if python3 /scripts/auth0-token.py \
                    --collection "${COLLECTION_FILE}" \
                    --environment "${ENVIRONMENT_FILE}" \
                    --output "${AUTH0_TOKEN_FILE}"
                then
                    refresh_success=true
                    echo "[auth0-refresh] Token refreshed successfully."
                    break
                fi

                echo "[auth0-refresh] Refresh failed."

                if [ "${attempt}" -lt "${AUTH0_REFRESH_RETRIES}" ]; then
                    echo "[auth0-refresh] Retrying in ${AUTH0_REFRESH_RETRY_SECONDS}s..."
                    sleep "${AUTH0_REFRESH_RETRY_SECONDS}"
                fi
            done

            if [ "${refresh_success}" != "true" ]; then
                echo "[WARN] Auth0 token refresh failed after all retry attempts."
                echo "[WARN] Existing token file was left unchanged."
            fi

        done
    ) &

    AUTH0_REFRESH_PID=$!

    log "Auth0 refresh worker started (PID ${AUTH0_REFRESH_PID})."

elif [ "${AUTH0_INITIAL_EXIT_CODE}" -eq 2 ]; then

    AUTH0_TOKEN=""

    export EXTERNAL_AUTH0_TOKEN="false"

    log "No Auth0 request exists in this collection."

else

    fail "Initial Auth0 token acquisition failed."

fi


section "Preparing JMeter Test Plan"

PREPARE_ARGS=(
    --collection "${COLLECTION_FILE}"
    --environment "${ENVIRONMENT_FILE}"
    --output "${JMX_FILE}"
    --threads "${THREADS}"
    --ramp-up "${RAMP_UP}"
    --duration "${DURATION}"
    --throughput-rpm "${THROUGHPUT_RPM}"
    --use-client-cert "${USE_CLIENT_CERT}"
)

if [ "${USE_CLIENT_CERT}" = "true" ]; then
    PREPARE_ARGS+=(
        --client-cert "${CERT_FILE}"
        --client-key "${KEY_FILE}"
    )
fi

python3 /scripts/prepare-test.py "${PREPARE_ARGS[@]}" \
    || fail "Failed to generate JMeter test plan."

[ -s "${JMX_FILE}" ] || fail "JMeter JMX file was not generated."

# Safety check: external Auth0 mode means the Auth0 request, including
# client_secret, must not be present in the generated JMX.
if [ "${EXTERNAL_AUTH0_TOKEN}" = "true" ]; then
    if grep -q '\[Auth0\] token request' "${JMX_FILE}"; then
        fail "Auth0 sampler unexpectedly exists in generated JMX."
    fi
fi

log "JMeter test plan generated successfully."

section "Running JMeter Load Test"

JMETER_ARGS=(
    -n
    -t "${JMX_FILE}"
    -l "${RESULT_FILE}"
    -j "${JMETER_LOG}"
    -e
    -o "${REPORT_DIR}"
)

# Token is supplied as a runtime JMeter property. It is not embedded
# into load-test.jmx.
if [ -n "${AUTH0_TOKEN}" ]; then
    JMETER_ARGS+=("-JAUTH0_TOKEN=${AUTH0_TOKEN}")
fi

# Only JMeter API requests see this keystore. Auth0 has already completed
# outside JMeter and therefore cannot inherit the client certificate.
if [ "${USE_CLIENT_CERT}" = "true" ]; then
    JMETER_ARGS+=(
        "-Djavax.net.ssl.keyStore=${PKCS12_FILE}"
        "-Djavax.net.ssl.keyStoreType=PKCS12"
        "-Djavax.net.ssl.keyStorePassword=${PKCS12_PASSWORD}"
    )
fi

JMETER_EXIT_CODE=0
jmeter "${JMETER_ARGS[@]}" || JMETER_EXIT_CODE=$?

if [ -n "${AUTH0_REFRESH_PID:-}" ]; then

    if kill -0 "${AUTH0_REFRESH_PID}" >/dev/null 2>&1; then
        kill "${AUTH0_REFRESH_PID}" >/dev/null 2>&1 || true
        wait "${AUTH0_REFRESH_PID}" 2>/dev/null || true
    fi

    log "Auth0 refresh worker stopped."
fi

AUTH0_TOKEN=""
rm -f "${AUTH0_TOKEN_FILE}" || true

echo "JMeter process exit code: ${JMETER_EXIT_CODE}"

# ============================================================
# PASS / FAIL RESPONSE-CODE SUMMARY
#
# This is reporting only. It does not change ECS/Jenkins status.
#
# Outputs:
#   - CloudWatch/ECS log: passed + failed counts by HTTP code
#   - report/pass-fail-summary.csv
#   - report/pass-fail-summary.json
#   - report/pass-fail-summary.html
#   - summary table injected into report/index.html
# ============================================================

if [ -s "${RESULT_FILE}" ]; then

    section "JMeter Pass / Fail Response Code Summary"

    python3 - \
        "${RESULT_FILE}" \
        "${REPORT_DIR}" \
        "${THREADS}" \
        "${RAMP_UP}" \
        "${DURATION}" \
        "${THROUGHPUT_RPM}" <<'PY'
import csv
import html
import json
import os
import sys
from collections import Counter, defaultdict

result_file = sys.argv[1]
report_dir = sys.argv[2]
threads = sys.argv[3]
ramp_up = sys.argv[4]
duration = sys.argv[5]
throughput_rpm = sys.argv[6]

os.makedirs(report_dir, exist_ok=True)

overall = Counter()
by_code = defaultdict(Counter)
by_label_code = defaultdict(Counter)

with open(
    result_file,
    "r",
    encoding="utf-8-sig",
    errors="replace",
    newline="",
) as handle:

    reader = csv.DictReader(handle)

    required = {
        "label",
        "responseCode",
        "responseMessage",
        "success",
    }

    missing = required.difference(reader.fieldnames or [])

    if missing:
        raise SystemExit(
            "result.jtl is missing required columns: "
            + ", ".join(sorted(missing))
        )

    for row in reader:
        success = (
            str(row.get("success", ""))
            .strip()
            .lower()
            == "true"
        )

        status = "PASS" if success else "FAIL"

        code = (
            str(row.get("responseCode", "")).strip()
            or "(empty)"
        )

        message = (
            str(row.get("responseMessage", "")).strip()
            or "(empty)"
        )

        label = (
            str(row.get("label", "")).strip()
            or "(empty)"
        )

        overall[status] += 1
        by_code[(code, message)][status] += 1
        by_label_code[(label, code, message)][status] += 1

total = overall["PASS"] + overall["FAIL"]

print("")
print("Test Configuration:")
print(f"  THREADS        : {threads}")
print(f"  RAMP_UP        : {ramp_up}s")
print(f"  DURATION       : {duration}s")
print(f"  THROUGHPUT_RPM : {throughput_rpm}")

print("")
print("Overall:")
print(f"  Total Samples  : {total}")
print(f"  Passed Samples : {overall['PASS']}")
print(f"  Failed Samples : {overall['FAIL']}")

print("")
print("---------------- PASS response codes ----------------")

pass_rows = []

for (code, message), counts in sorted(
    by_code.items(),
    key=lambda item: (
        -item[1]["PASS"],
        item[0][0],
        item[0][1],
    ),
):
    if counts["PASS"] <= 0:
        continue

    pass_rows.append({
        "responseCode": code,
        "responseMessage": message,
        "passCount": counts["PASS"],
        "failCount": counts["FAIL"],
        "totalCount": counts["PASS"] + counts["FAIL"],
    })

    print(
        f"{counts['PASS']:8d} | "
        f"{code} | {message}"
    )

if not pass_rows:
    print("       0 | No passed response codes")

print("")
print("---------------- FAIL response codes ----------------")

fail_rows = []

for (code, message), counts in sorted(
    by_code.items(),
    key=lambda item: (
        -item[1]["FAIL"],
        item[0][0],
        item[0][1],
    ),
):
    if counts["FAIL"] <= 0:
        continue

    fail_rows.append({
        "responseCode": code,
        "responseMessage": message,
        "passCount": counts["PASS"],
        "failCount": counts["FAIL"],
        "totalCount": counts["PASS"] + counts["FAIL"],
    })

    print(
        f"{counts['FAIL']:8d} | "
        f"{code} | {message}"
    )

if not fail_rows:
    print("       0 | No failed response codes")

print("")
print("------------ PASS by sampler / response code ------------")

for (label, code, message), counts in sorted(
    by_label_code.items(),
    key=lambda item: (
        -item[1]["PASS"],
        item[0][0],
        item[0][1],
    ),
):
    if counts["PASS"] <= 0:
        continue

    print(
        f"{counts['PASS']:8d} | "
        f"{label} | {code} | {message}"
    )

# --------------------------------------------------------
# CSV
# --------------------------------------------------------

csv_path = os.path.join(
    report_dir,
    "pass-fail-summary.csv",
)

with open(
    csv_path,
    "w",
    encoding="utf-8",
    newline="",
) as handle:

    writer = csv.writer(handle)

    writer.writerow([
        "Sampler",
        "Response Code",
        "Response Message",
        "Pass Count",
        "Fail Count",
        "Total Count",
    ])

    for (label, code, message), counts in sorted(
        by_label_code.items(),
        key=lambda item: (
            item[0][0],
            item[0][1],
            item[0][2],
        ),
    ):
        writer.writerow([
            label,
            code,
            message,
            counts["PASS"],
            counts["FAIL"],
            counts["PASS"] + counts["FAIL"],
        ])

# --------------------------------------------------------
# JSON
# --------------------------------------------------------

json_path = os.path.join(
    report_dir,
    "pass-fail-summary.json",
)

json_data = {
    "testConfiguration": {
        "threads": threads,
        "rampUpSeconds": ramp_up,
        "durationSeconds": duration,
        "throughputRps": throughput_rpm,
    },
    "totalSamples": total,
    "passedSamples": overall["PASS"],
    "failedSamples": overall["FAIL"],
    "byResponseCode": [],
    "bySamplerAndResponseCode": [],
}

for (code, message), counts in sorted(
    by_code.items(),
    key=lambda item: (
        item[0][0],
        item[0][1],
    ),
):
    json_data["byResponseCode"].append({
        "responseCode": code,
        "responseMessage": message,
        "passCount": counts["PASS"],
        "failCount": counts["FAIL"],
        "totalCount": counts["PASS"] + counts["FAIL"],
    })

for (label, code, message), counts in sorted(
    by_label_code.items(),
    key=lambda item: (
        item[0][0],
        item[0][1],
        item[0][2],
    ),
):
    json_data["bySamplerAndResponseCode"].append({
        "sampler": label,
        "responseCode": code,
        "responseMessage": message,
        "passCount": counts["PASS"],
        "failCount": counts["FAIL"],
        "totalCount": counts["PASS"] + counts["FAIL"],
    })

with open(
    json_path,
    "w",
    encoding="utf-8",
) as handle:
    json.dump(
        json_data,
        handle,
        indent=2,
    )

# --------------------------------------------------------
# HTML summary
# --------------------------------------------------------

def pct(value, denominator):
    if denominator <= 0:
        return 0.0
    return (value / denominator) * 100.0

rows_html = []

for (label, code, message), counts in sorted(
    by_label_code.items(),
    key=lambda item: (
        item[0][0],
        item[0][1],
        item[0][2],
    ),
):
    row_total = counts["PASS"] + counts["FAIL"]

    rows_html.append(
        "<tr>"
        f"<td>{html.escape(label)}</td>"
        f"<td>{html.escape(code)}</td>"
        f"<td>{html.escape(message)}</td>"
        f"<td>{counts['PASS']}</td>"
        f"<td>{counts['FAIL']}</td>"
        f"<td>{row_total}</td>"
        f"<td>{pct(counts['PASS'], row_total):.2f}%</td>"
        "</tr>"
    )

summary_html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>JMeter Pass / Fail Summary</title>
<style>
body {{
    font-family: Arial, sans-serif;
    margin: 32px;
    color: #222;
}}
h1, h2 {{
    margin-bottom: 12px;
}}
.cards {{
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    margin: 20px 0 28px;
}}
.card {{
    border: 1px solid #ddd;
    border-radius: 8px;
    padding: 16px 22px;
    min-width: 180px;
}}
.card .value {{
    font-size: 28px;
    font-weight: bold;
}}
table {{
    width: 100%;
    border-collapse: collapse;
    margin-top: 16px;
}}
th, td {{
    border: 1px solid #ddd;
    padding: 9px;
    text-align: left;
}}
th {{
    background: #f4f4f4;
}}
</style>
</head>
<body>

<h1>JMeter Pass / Fail Summary</h1>

<h2>Test Configuration</h2>

<div class="cards">
    <div class="card">
        <div>Threads</div>
        <div class="value">{html.escape(str(threads))}</div>
    </div>

    <div class="card">
        <div>Ramp Up</div>
        <div class="value">{html.escape(str(ramp_up))}s</div>
    </div>

    <div class="card">
        <div>Duration</div>
        <div class="value">{html.escape(str(duration))}s</div>
    </div>

    <div class="card">
        <div>Throughput</div>
        <div class="value">{html.escape(str(throughput_rpm))}</div>
        <div>requests/sec</div>
    </div>
</div>

<h2>Execution Summary</h2>

<div class="cards">
    <div class="card">
        <div>Total Samples</div>
        <div class="value">{total}</div>
    </div>

    <div class="card">
        <div>Passed Samples</div>
        <div class="value">{overall['PASS']}</div>
        <div>{pct(overall['PASS'], total):.2f}%</div>
    </div>

    <div class="card">
        <div>Failed Samples</div>
        <div class="value">{overall['FAIL']}</div>
        <div>{pct(overall['FAIL'], total):.2f}%</div>
    </div>
</div>

<h2>Pass / Fail Count by Sampler and Response Code</h2>

<table>
<thead>
<tr>
    <th>Sampler</th>
    <th>Response Code</th>
    <th>Response Message</th>
    <th>Pass Count</th>
    <th>Fail Count</th>
    <th>Total Count</th>
    <th>Pass %</th>
</tr>
</thead>
<tbody>
{''.join(rows_html)}
</tbody>
</table>

</body>
</html>
"""

summary_path = os.path.join(
    report_dir,
    "pass-fail-summary.html",
)

with open(
    summary_path,
    "w",
    encoding="utf-8",
) as handle:
    handle.write(summary_html)

# --------------------------------------------------------
# Add the same summary table to the standard JMeter report.
# This keeps the normal JMeter dashboard and adds the requested
# pass count + response code section near the bottom.
# --------------------------------------------------------

index_path = os.path.join(
    report_dir,
    "index.html",
)

if os.path.isfile(index_path):

    with open(
        index_path,
        "r",
        encoding="utf-8",
        errors="replace",
    ) as handle:
        index_html = handle.read()

    injected = f"""
<section id="custom-pass-fail-summary"
         style="margin:30px; padding:20px; border:1px solid #ddd;">
<h2>Load Test Configuration</h2>

<table style="width:100%; border-collapse:collapse; margin-bottom:20px;">
<thead>
<tr>
    <th style="border:1px solid #ddd;padding:8px;">Threads</th>
    <th style="border:1px solid #ddd;padding:8px;">Ramp Up</th>
    <th style="border:1px solid #ddd;padding:8px;">Duration</th>
    <th style="border:1px solid #ddd;padding:8px;">Throughput RPM</th>
</tr>
</thead>
<tbody>
<tr>
    <td style="border:1px solid #ddd;padding:8px;">{html.escape(str(threads))}</td>
    <td style="border:1px solid #ddd;padding:8px;">{html.escape(str(ramp_up))}s</td>
    <td style="border:1px solid #ddd;padding:8px;">{html.escape(str(duration))}s</td>
    <td style="border:1px solid #ddd;padding:8px;">{html.escape(str(throughput_rpm))}</td>
</tr>
</tbody>
</table>

<h2>Pass / Fail by Response Code</h2>

<p>
<strong>Total:</strong> {total}
&nbsp;&nbsp;
<strong>Passed:</strong> {overall['PASS']}
&nbsp;&nbsp;
<strong>Failed:</strong> {overall['FAIL']}
</p>

<p>
<a href="pass-fail-summary.html">
Open detailed Pass / Fail summary
</a>
</p>

<table style="width:100%; border-collapse:collapse;">
<thead>
<tr>
    <th style="border:1px solid #ddd;padding:8px;">Sampler</th>
    <th style="border:1px solid #ddd;padding:8px;">Code</th>
    <th style="border:1px solid #ddd;padding:8px;">Message</th>
    <th style="border:1px solid #ddd;padding:8px;">Pass</th>
    <th style="border:1px solid #ddd;padding:8px;">Fail</th>
    <th style="border:1px solid #ddd;padding:8px;">Total</th>
</tr>
</thead>
<tbody>
{''.join(
    "<tr>"
    f"<td style='border:1px solid #ddd;padding:8px;'>{html.escape(label)}</td>"
    f"<td style='border:1px solid #ddd;padding:8px;'>{html.escape(code)}</td>"
    f"<td style='border:1px solid #ddd;padding:8px;'>{html.escape(message)}</td>"
    f"<td style='border:1px solid #ddd;padding:8px;'>{counts['PASS']}</td>"
    f"<td style='border:1px solid #ddd;padding:8px;'>{counts['FAIL']}</td>"
    f"<td style='border:1px solid #ddd;padding:8px;'>{counts['PASS'] + counts['FAIL']}</td>"
    "</tr>"
    for (label, code, message), counts in sorted(
        by_label_code.items(),
        key=lambda item: (
            item[0][0],
            item[0][1],
            item[0][2],
        ),
    )
)}
</tbody>
</table>
</section>
"""

    if "</body>" in index_html:
        index_html = index_html.replace(
            "</body>",
            injected + "\n</body>",
            1,
        )
    else:
        index_html += injected

    with open(
        index_path,
        "w",
        encoding="utf-8",
    ) as handle:
        handle.write(index_html)

print("")
print("[summary] Created:")
print("[summary] report/pass-fail-summary.html")
print("[summary] report/pass-fail-summary.csv")
print("[summary] report/pass-fail-summary.json")
print("[summary] Added Pass / Fail table to report/index.html")
PY

else

    warn "result.jtl is missing or empty; pass/fail response-code summary was not generated."

fi


# ============================================================
# SMART DETAILED FINAL REPORT
# ============================================================

if [ -s "${RESULT_FILE}" ]; then

    section "Generating Smart Detailed Final Report"

    python3 /scripts/generate-report.py \
        --result "${RESULT_FILE}" \
        --report-dir "${REPORT_DIR}" \
        --threads "${THREADS}" \
        --ramp-up "${RAMP_UP}" \
        --duration "${DURATION}" \
        --throughput-rpm "${THROUGHPUT_RPM}" \
        || warn "Smart detailed report generation failed."

else

    warn "result.jtl is missing or empty; smart report was not generated."

fi

section "Uploading JMeter Results"

[ -f "${RESULT_FILE}" ] && \
    aws s3 cp "${RESULT_FILE}" "${S3_RESULT_URI}/result.jtl" --only-show-errors \
    || warn "result.jtl was not uploaded."

[ -f "${JMETER_LOG}" ] && \
    aws s3 cp "${JMETER_LOG}" "${S3_RESULT_URI}/jmeter.log" --only-show-errors \
    || warn "jmeter.log was not uploaded."


[ -f "${OUTPUT_DIR}/error-responses.jsonl" ] && \
    aws s3 cp \
        "${OUTPUT_DIR}/error-responses.jsonl" \
        "${S3_RESULT_URI}/error-responses.jsonl" \
    || warn "error-responses.jsonl was not uploaded."

[ -f "${JMX_FILE}" ] && \
    aws s3 cp "${JMX_FILE}" "${S3_RESULT_URI}/load-test.jmx" \
    || warn "load-test.jmx was not uploaded."

if [ -d "${REPORT_DIR}" ]; then
    aws s3 cp \
        "${REPORT_DIR}/" \
        "${S3_RESULT_URI}/report/" \
        --recursive \
        || warn "HTML report was not completely uploaded."
fi

if [ "${JMETER_EXIT_CODE}" -ne 0 ]; then
    fail "JMeter process failed with exit code ${JMETER_EXIT_CODE}."
fi

section "Checking JMeter Test Results"

[ -s "${RESULT_FILE}" ] || fail "JMeter result file is missing or empty."

SUCCESS_COLUMN="$(
    awk -F',' '
        NR == 1 {
            for (i = 1; i <= NF; i++) {
                gsub(/\r/, "", $i)
                if ($i == "success") {
                    print i
                    exit
                }
            }
        }
    ' "${RESULT_FILE}"
)"

[ -n "${SUCCESS_COLUMN}" ] \
    || fail "Could not find success column in result.jtl."

TOTAL_SAMPLES="$(
    awk -F',' 'NR > 1 { total++ } END { print total + 0 }' \
        "${RESULT_FILE}"
)"

FAILED_SAMPLES="$(
    awk -F',' -v success_column="${SUCCESS_COLUMN}" '
        NR > 1 {
            value=$success_column
            gsub(/\r/, "", value)
            if (value == "false") failed++
        }
        END { print failed + 0 }
    ' "${RESULT_FILE}"
)"

PASSED_SAMPLES=$((TOTAL_SAMPLES - FAILED_SAMPLES))

echo "Total Samples  : ${TOTAL_SAMPLES}"
echo "Passed Samples : ${PASSED_SAMPLES}"
echo "Failed Samples : ${FAILED_SAMPLES}"

[ "${TOTAL_SAMPLES}" -gt 0 ] || fail "JMeter generated zero samples."

if [ "${FAILED_SAMPLES}" -gt 0 ]; then
    echo ""
    echo "============================================================"
    echo "JMeter Request Failures Detected - REPORTING ONLY"
    echo "============================================================"
    echo ""
    echo "IMPORTANT:"
    echo "HTTP/JMeter sample failures do NOT fail the ECS task."
    echo "They remain available in result.jtl and the HTML report."
    echo ""
    echo "---------------- Failed sample summary ----------------"

    awk -F',' -v success_column="${SUCCESS_COLUMN}" '
        NR == 1 {
            for (i = 1; i <= NF; i++) {
                gsub(/\r/, "", $i)
                if ($i == "responseCode") response_code=i
                if ($i == "responseMessage") response_message=i
                if ($i == "label") label=i
            }
            next
        }
        {
            value=$success_column
            gsub(/\r/, "", value)
            if (value == "false") {
                print $label " | " $response_code " | " $response_message
            }
        }
    ' "${RESULT_FILE}" \
        | sort \
        | uniq -c \
        | sort -nr \
        | head -30
fi

section "JMeter Load Test Completed"

echo "Total Samples  : ${TOTAL_SAMPLES}"
echo "Passed Samples : ${PASSED_SAMPLES}"
echo "Failed Samples : ${FAILED_SAMPLES}"
echo ""
echo "Pipeline status policy:"
echo "  - API/JMeter sample failures: REPORT ONLY"
echo "  - Runtime/infrastructure failures: FAIL ECS/Jenkins"
echo ""
echo "Container exit code: 0"

exit 0
