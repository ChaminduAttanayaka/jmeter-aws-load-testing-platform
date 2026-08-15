/*
 * ============================================================
 * JMeter / Postman Load Test - EC2 m7i x86_64 Edition
 * Jenkins -> S3 -> SSM -> EC2 Docker/JMeter -> S3 Results
 * ============================================================
 */

def aws_service_user_credentials_id = 'AWS'
def aws_service_role_account_id = '${AWS_ACCOUNT_ID}'
def aws_service_role_account_name = 'SharedOrganizationAccountAccessRole'
def aws_region = 'ap-southeast-1'

def s3_input_bucket = 'your-jmeter-input-bucket'
def s3_result_bucket = 'your-jmeter-results-bucket'

def ec2_name_tag = 'jmeter-load-generator'
def ec2_runner = '/opt/jmeter/run-test.sh'

pipeline {
    agent any

    options {
        timestamps()
        disableConcurrentBuilds()
        skipDefaultCheckout(true)
    }

    parameters {
        stashedFile(name: 'POSTMAN_COLLECTION', description: 'Upload Postman collection JSON')
        stashedFile(name: 'POSTMAN_ENVIRONMENT', description: 'Upload Postman environment JSON')
        choice(name: 'USE_CLIENT_CERT', choices: ['false', 'true'], description: 'Use client certificate authentication')
        stashedFile(name: 'CLIENT_CERT', description: 'Upload client certificate (.crt)')
        stashedFile(name: 'CLIENT_KEY', description: 'Upload client private key (.key)')
        string(name: 'HOST_EXT', defaultValue: '', description: 'Optional external host override')
        string(name: 'HOST_INT', defaultValue: '', description: 'Optional internal host override')
        string(name: 'THREADS', defaultValue: '50', description: 'Concurrent JMeter users')
        string(name: 'RAMP_UP', defaultValue: '30', description: 'Ramp-up time in seconds')
        string(name: 'DURATION', defaultValue: '300', description: 'Test duration in seconds')
        string(name: 'THROUGHPUT_RPM', defaultValue: '0', description: 'Total target requests/minute; 0 = unlimited')
    }

    stages {
        stage('Prepare Workspace') {
            steps {
                deleteDir()
                sh 'mkdir -p input output'
            }
        }

        stage('Retrieve Input Files') {
            steps {
                dir('input') {
                    unstash 'POSTMAN_COLLECTION'
                    unstash 'POSTMAN_ENVIRONMENT'
                    sh '''
                        set -e
                        mv POSTMAN_COLLECTION collection.json
                        mv POSTMAN_ENVIRONMENT environment.json
                    '''

                    script {
                        if (params.USE_CLIENT_CERT == 'true') {
                            unstash 'CLIENT_CERT'
                            unstash 'CLIENT_KEY'
                            sh '''
                                set -e
                                mv CLIENT_CERT client.crt
                                mv CLIENT_KEY client.key
                                chmod 600 client.key
                            '''
                        }
                    }
                }
            }
        }

        stage('Validate Inputs') {
            steps {
                script {
                    if (!(params.THREADS ==~ /^[0-9]+$/) || params.THREADS.toInteger() <= 0) {
                        error('THREADS must be an integer greater than 0')
                    }
                    if (!(params.RAMP_UP ==~ /^[0-9]+$/) || params.RAMP_UP.toInteger() < 0) {
                        error('RAMP_UP must be an integer >= 0')
                    }
                    if (!(params.DURATION ==~ /^[0-9]+$/) || params.DURATION.toInteger() <= 0) {
                        error('DURATION must be an integer greater than 0')
                    }
                    if (!(params.THROUGHPUT_RPM ==~ /^[0-9]+([.][0-9]+)?$/) || params.THROUGHPUT_RPM.toBigDecimal() < 0) {
                        error('THROUGHPUT_RPM must be 0 or a positive number')
                    }
                }

                sh '''
                    set -e
                    jq empty input/collection.json
                    jq empty input/environment.json
                '''

                script {
                    if (params.USE_CLIENT_CERT == 'true') {
                        sh '''
                            set -e
                            openssl x509 -in input/client.crt -noout -subject -issuer -dates
                            openssl x509 -checkend 0 -noout -in input/client.crt
                            openssl pkey -in input/client.key -check -noout
                            CERT_HASH=$(openssl x509 -in input/client.crt -pubkey -noout | openssl pkey -pubin -outform DER 2>/dev/null | openssl sha256)
                            KEY_HASH=$(openssl pkey -in input/client.key -pubout -outform DER 2>/dev/null | openssl sha256)
                            [ "$CERT_HASH" = "$KEY_HASH" ] || { echo 'Certificate/private key mismatch'; exit 1; }
                        '''
                    }
                }
            }
        }

        stage('Verify AWS Identity') {
            steps {
                // Jenkins agent and JMeter EC2 use the same IAM role.
                // Use the EC2 instance profile directly so long tests do not
                // depend on a short-lived STS AssumeRole session.
                sh """
                    set -e
                    aws sts get-caller-identity --region '${aws_region}'
                """
            }
        }

        stage('Prepare S3 Locations') {
            steps {
                script {
                    def safeJobName = env.JOB_NAME.replaceAll('[^A-Za-z0-9_.-]', '-')
                    env.SAFE_JOB_NAME = safeJobName
                    env.S3_INPUT_URI = "s3://${s3_input_bucket}/jmeter-input/${safeJobName}/${env.BUILD_NUMBER}"
                    env.S3_RESULT_URI = "s3://${s3_result_bucket}/jmeter-results/${safeJobName}/${env.BUILD_NUMBER}"

                    writeFile file: 'runtime.env', text: """THREADS=${params.THREADS}
RAMP_UP=${params.RAMP_UP}
DURATION=${params.DURATION}
THROUGHPUT_RPM=${params.THROUGHPUT_RPM}
USE_CLIENT_CERT=${params.USE_CLIENT_CERT}
HOST_EXT=${params.HOST_EXT ?: ''}
HOST_INT=${params.HOST_INT ?: ''}
JENKINS_BUILD_NUMBER=${env.BUILD_NUMBER}
JENKINS_JOB_NAME=${safeJobName}
"""
                }
            }
        }

        stage('Upload Inputs') {
            steps {
                sh """
                    set -e
                    aws s3 cp input/collection.json '${env.S3_INPUT_URI}/collection.json' --sse AES256 --region '${aws_region}' --only-show-errors
                    aws s3 cp input/environment.json '${env.S3_INPUT_URI}/environment.json' --sse AES256 --region '${aws_region}' --only-show-errors
                    aws s3 cp runtime.env '${env.S3_INPUT_URI}/runtime.env' --sse AES256 --region '${aws_region}' --only-show-errors
                """

                script {
                    if (params.USE_CLIENT_CERT == 'true') {
                        sh """
                            set -e
                            aws s3 cp input/client.crt '${env.S3_INPUT_URI}/client.crt' --sse AES256 --region '${aws_region}' --only-show-errors
                            aws s3 cp input/client.key '${env.S3_INPUT_URI}/client.key' --sse AES256 --region '${aws_region}' --only-show-errors
                        """
                    }
                }
            }
        }

        stage('Discover EC2 Generator') {
            steps {
                script {
                    env.EC2_INSTANCE_ID = sh(
                        script: """
                            aws ec2 describe-instances \\
                              --region '${aws_region}' \\
                              --filters \\
                                'Name=tag:Name,Values=${ec2_name_tag}' \\
                                'Name=instance-state-name,Values=running' \\
                              --query 'Reservations[].Instances[].InstanceId' \\
                              --output text | awk '{print \$1}'
                        """,
                        returnStdout: true
                    ).trim()

                    if (!env.EC2_INSTANCE_ID || env.EC2_INSTANCE_ID == 'None') {
                        error("No running EC2 instance found with Name=${ec2_name_tag}")
                    }

                    echo "EC2 JMeter generator: ${env.EC2_INSTANCE_ID}"
                }
            }
        }

        stage('Verify SSM') {
            steps {
                sh """
                    set -e
                    STATUS=\$(aws ssm describe-instance-information \\
                      --region '${aws_region}' \\
                      --filters Key=InstanceIds,Values='${env.EC2_INSTANCE_ID}' \\
                      --query 'InstanceInformationList[0].PingStatus' \\
                      --output text)
                    echo "SSM status: \$STATUS"
                    [ "\$STATUS" = 'Online' ]
                """
            }
        }

        stage('Pre-run EC2 Cleanup') {
            steps {
                script {
                    writeFile file: 'ssm-cleanup-before.json', text: groovy.json.JsonOutput.toJson([
                        commands: [
                            "sudo docker stop -t 30 jmeter-loadtest >/dev/null 2>&1 || true",
                            "sudo docker rm -f jmeter-loadtest >/dev/null 2>&1 || true",
                            "sudo rm -rf /opt/jmeter/jobs/${env.BUILD_NUMBER} || true"
                        ]
                    ])

                    def cleanupCommandId = sh(
                        script: """
                            set -e
                            aws ssm send-command \
                              --instance-ids '${env.EC2_INSTANCE_ID}' \
                              --document-name 'AWS-RunShellScript' \
                              --comment 'JMeter pre-run cleanup ${env.BUILD_NUMBER}' \
                              --parameters file://ssm-cleanup-before.json \
                              --region '${aws_region}' \
                              --query 'Command.CommandId' \
                              --output text
                        """,
                        returnStdout: true
                    ).trim()

                    sh """
                        set -e
                        aws ssm wait command-executed \
                          --command-id '${cleanupCommandId}' \
                          --instance-id '${env.EC2_INSTANCE_ID}' \
                          --region '${aws_region}'
                    """
                }
            }
        }

        stage('Run JMeter on EC2') {
            steps {
                script {
                    def expectedSeconds =
                        params.DURATION.toInteger() +
                        params.RAMP_UP.toInteger()

                    // Dynamic/common timeout configuration.
                    // AWS-RunShellScript defaults to 3600 seconds unless
                    // executionTimeout is explicitly provided.
                    //
                    // No per-test hard coding is required:
                    // SSM timeout = DURATION + RAMP_UP + grace.
                    def ssmGraceSeconds = 7200
                    def ssmExecutionTimeout =
                        expectedSeconds + ssmGraceSeconds

                    def command =
                        "sudo ${ec2_runner} " +
                        "'${env.S3_INPUT_URI}' " +
                        "'${env.S3_RESULT_URI}' " +
                        "'${env.BUILD_NUMBER}'"

                    writeFile(
                        file: 'ssm-parameters.json',
                        text: groovy.json.JsonOutput.toJson([
                            commands: [command],
                            executionTimeout: ["${ssmExecutionTimeout}"]
                        ])
                    )

                    env.SSM_COMMAND_ID = sh(
                        script: """
                            aws ssm send-command \\
                              --instance-ids '${env.EC2_INSTANCE_ID}' \\
                              --document-name 'AWS-RunShellScript' \\
                              --comment 'JMeter Jenkins build ${env.BUILD_NUMBER}' \\
                              --parameters file://ssm-parameters.json \\
                              --timeout-seconds '${ssmExecutionTimeout}' \\
                              --region '${aws_region}' \\
                              --query 'Command.CommandId' \\
                              --output text
                        """,
                        returnStdout: true
                    ).trim()

                    echo "SSM Command ID: ${env.SSM_COMMAND_ID}"
                    echo "Requested test + ramp-up: ${expectedSeconds} seconds"
                    echo "SSM grace: ${ssmGraceSeconds} seconds"
                    echo "SSM execution timeout: ${ssmExecutionTimeout} seconds"

                    // No Jenkins timeout wrapper: long tests can run 6h+ without Jenkinsfile aborting them.
                    waitUntil {
                            def status = sh(
                                script: """
                                    aws ssm get-command-invocation \\
                                      --command-id '${env.SSM_COMMAND_ID}' \\
                                      --instance-id '${env.EC2_INSTANCE_ID}' \\
                                      --region '${aws_region}' \\
                                      --query 'Status' \\
                                      --output text
                                """,
                                returnStdout: true
                            ).trim()

                            echo "SSM/JMeter status: ${status}"
                            if (status == 'Success') return true

                            if (['Failed','Cancelled','TimedOut','Cancelling'].contains(status)) {
                                sh """
                                    aws ssm get-command-invocation \\
                                      --command-id '${env.SSM_COMMAND_ID}' \\
                                      --instance-id '${env.EC2_INSTANCE_ID}' \\
                                      --region '${aws_region}' || true
                                """
                                error("EC2 JMeter execution failed with SSM status ${status}")
                            }

                            sleep(time: 15, unit: 'SECONDS')
                            return false
                    }
                }
            }
        }

        stage('Verify Results') {
            steps {
                sh """
                    set -e
                    aws s3 ls '${env.S3_RESULT_URI}/result.jtl' --region '${aws_region}' >/dev/null
                    aws s3 ls '${env.S3_RESULT_URI}/report/smart-detailed-report.html' --region '${aws_region}' >/dev/null
                    echo 'JMeter result and smart report found.'
                """
            }
        }
    }

    post {
        always {
            script {
                // Critical remote cleanup: if Jenkins is aborted/fails while the
                // EC2 load test is still running, cancel the SSM command and stop
                // the JMeter container so it cannot continue unattended.
                if (env.EC2_INSTANCE_ID?.trim()) {
                    if (env.SSM_COMMAND_ID?.trim()) {
                        sh """
                            aws ssm cancel-command \
                              --command-id '${env.SSM_COMMAND_ID}' \
                              --region '${aws_region}' \
                              >/dev/null 2>&1 || true
                        """
                    }

                    writeFile file: 'ssm-cleanup-final.json', text: groovy.json.JsonOutput.toJson([
                        commands: [
                            "sudo docker stop -t 120 jmeter-loadtest >/dev/null 2>&1 || true",
                            "sudo docker rm -f jmeter-loadtest >/dev/null 2>&1 || true",
                            "sudo rm -rf /opt/jmeter/jobs/${env.BUILD_NUMBER} || true",
                            "sudo docker container prune -f >/dev/null 2>&1 || true"
                        ]
                    ])

                    sh """
                        CLEANUP_COMMAND_ID=\$(
                          aws ssm send-command \
                            --instance-ids '${env.EC2_INSTANCE_ID}' \
                            --document-name 'AWS-RunShellScript' \
                            --comment 'JMeter final cleanup ${env.BUILD_NUMBER}' \
                            --parameters file://ssm-cleanup-final.json \
                            --region '${aws_region}' \
                            --query 'Command.CommandId' \
                            --output text 2>/dev/null || true
                        )

                        if [ -n "\$CLEANUP_COMMAND_ID" ] && [ "\$CLEANUP_COMMAND_ID" != "None" ]; then
                          aws ssm wait command-executed \
                            --command-id "\$CLEANUP_COMMAND_ID" \
                            --instance-id '${env.EC2_INSTANCE_ID}' \
                            --region '${aws_region}' \
                            >/dev/null 2>&1 || true
                        fi
                    """
                }

                // ------------------------------------------------------------
                // S3 INPUT CLEANUP
                // ------------------------------------------------------------
                // Delete only this Jenkins build's temporary input prefix.
                // Results are NOT deleted.
                //
                // This runs after remote EC2/container cleanup, so the JMeter
                // container cannot still depend on collection/environment/cert
                // files from this S3 input location.
                if (env.S3_INPUT_URI?.trim()) {
                    echo "Cleaning temporary S3 input: ${env.S3_INPUT_URI}/"

                    sh """
                        aws s3 rm                           '${env.S3_INPUT_URI}/'                           --recursive                           --region '${aws_region}'                           --only-show-errors || true
                    """

                    echo "Temporary S3 input cleanup completed."
                }
            }

            echo "S3 results: ${env.S3_RESULT_URI ?: 'not-created'}"
            echo "S3 input cleaned: ${env.S3_INPUT_URI ?: 'not-created'}"
            echo "EC2 instance: ${env.EC2_INSTANCE_ID ?: 'not-discovered'}"
            echo "SSM command: ${env.SSM_COMMAND_ID ?: 'not-created'}"

            // Jenkins-agent workspace cleanup.
            deleteDir()
        }
    }
}
