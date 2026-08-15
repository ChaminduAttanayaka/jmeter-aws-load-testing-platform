# Security

Do not commit credentials, access tokens, client certificates/private keys,
real Postman environments, internal API endpoints, production payloads, JTL
files, or customer data.

Prefer IAM roles / instance profiles instead of static AWS credentials. Keep
S3 buckets private and apply least-privilege IAM permissions.

If you discover a security issue, report it privately to the repository owner.
