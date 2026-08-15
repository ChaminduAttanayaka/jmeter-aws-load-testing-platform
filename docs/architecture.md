# Architecture

```text
Jenkins Agent
    |
    | 1. Upload collection/environment/runtime inputs
    v
Amazon S3 (temporary input prefix)
    |
    | 2. AWS Systems Manager Run Command
    v
Dedicated EC2 Load Generator
    |
    | 3. Pull Docker image from ECR
    v
Docker + Apache JMeter
    |
    | 4. Execute API load test
    v
Target APIs
    |
    | 5. Generate JTL / JMeter dashboard / smart report
    v
Amazon S3 (results prefix)
    |
    | 6. Jenkins verifies results
    v
Cleanup temporary S3 inputs + stale EC2 container state
```
