def image = ''
def version = ''
def pending = true

pipeline {
    agent none
    options {
        timestamps()
        timeout(time: 40, unit: 'MINUTES')
    }
    stages {
        stage('Build') {
            agent {
                kubernetes {
                    yaml '''
                        spec:
                          automountServiceAccountToken: false
                          enableServiceLinks: false
                          containers:
                            - name: jdk
                              image: eclipse-temurin:25-jdk-noble
                              command: [sleep, infinity]
                              env:
                                - {name: DOCKER_HOST, value: "unix:///docker/docker.sock"}
                              resources:
                                requests: {cpu: 500m, memory: 1Gi}
                                limits: {memory: 3Gi}
                              volumeMounts:
                                - {name: docker-socket, mountPath: /docker}
                                - {name: maven, mountPath: /root/.m2}
                            - name: docker
                              image: docker:29.10.2-dind
                              args: [dockerd, "--host=unix:///docker/docker.sock", "--insecure-registry=switchboard-registry:5000"]
                              env:
                                - {name: DOCKER_HOST, value: "unix:///docker/docker.sock"}
                              securityContext: {privileged: true}
                              resources:
                                requests: {cpu: 500m, memory: 1Gi}
                                limits: {memory: 3Gi}
                              volumeMounts:
                                - {name: docker-socket, mountPath: /docker}
                                - {name: docker-data, mountPath: /var/lib/docker}
                          volumes:
                            - name: docker-socket
                              emptyDir: {}
                            - name: docker-data
                              persistentVolumeClaim: {claimName: build-docker}
                            - name: maven
                              persistentVolumeClaim: {claimName: build-maven}
                    '''
                }
            }
            stages {
                stage('Checkout') {
                    steps {
                        script {
                            def source = git(url: "https://github.com/CassioCintra/${service}.git", branch: branch)
                            if (release) {
                                writeFile(file: "${env.WORKSPACE_TMP}/next-version.sh", text: nextVersionScript, encoding: 'Base64')
                                def answer = sh(script: 'sh "$WORKSPACE_TMP/next-version.sh"', returnStdout: true).trim().tokenize(' ')
                                pending = answer[0] == 'new'
                                version = answer[1] ?: ''
                                image = version ? "cassiocintra/${service}:${version}" : ''
                                currentBuild.description = version ?: 'Sem mudanças para publicar'
                            } else {
                                image = "switchboard-registry:5000/${service}:${source.GIT_COMMIT.take(7)}"
                                currentBuild.description = source.GIT_COMMIT.take(7)
                            }
                        }
                        container('docker') {
                            sh 'timeout 60 sh -c "until docker info >/dev/null 2>&1; do sleep 1; done"'
                        }
                    }
                }
                stage('Test') {
                    when { expression { image && pending } }
                    steps {
                        container('jdk') { sh './mvnw -B -ntp verify' }
                    }
                    post {
                        always { junit 'target/surefire-reports/*.xml' }
                    }
                }
                stage('Image') {
                    when { expression { image && pending } }
                    steps {
                        container('docker') {
                            sh "docker build -t ${image} ."
                            script {
                                if (release) {
                                    withCredentials([usernamePassword(credentialsId: 'docker-hub', usernameVariable: 'DOCKER_HUB_USER', passwordVariable: 'DOCKER_HUB_TOKEN')]) {
                                        sh 'set +x; printf %s "$DOCKER_HUB_TOKEN" | docker login -u "$DOCKER_HUB_USER" --password-stdin'
                                        sh "docker push ${image}"
                                    }
                                } else {
                                    sh "docker push ${image}"
                                }
                            }
                        }
                    }
                    post {
                        always {
                            container('docker') {
                                sh "docker logout; docker image rm ${image} || true"
                            }
                        }
                    }
                }
                stage('Tag') {
                    when { expression { release && image && pending } }
                    steps {
                        withCredentials([usernamePassword(credentialsId: 'github', usernameVariable: 'GITHUB_USER', passwordVariable: 'GITHUB_TOKEN')]) {
                            sh "git tag v${version}"
                            sh """
                                git -c credential.helper='!f() { echo username=\$GITHUB_USER; echo password=\$GITHUB_TOKEN; }; f' \
                                    push origin v${version}
                            """
                        }
                    }
                }
            }
        }
        stage('Deploy') {
            when {
                beforeAgent true
                expression { image }
            }
            agent {
                kubernetes {
                    yaml '''
                        spec:
                          serviceAccountName: deployer
                          enableServiceLinks: false
                          containers:
                            - name: kubectl
                              image: alpine/kubectl:1.35.4
                              command: [sleep, infinity]
                    '''
                }
            }
            options { skipDefaultCheckout() }
            steps {
                container('kubectl') {
                    sh """
                        kubectl -n ${namespace} set image deployment/${deployment} app=${image}
                        if ! kubectl -n ${namespace} rollout status deployment/${deployment} --timeout=300s; then
                            kubectl -n ${namespace} rollout undo deployment/${deployment}
                            kubectl -n ${namespace} rollout status deployment/${deployment} --timeout=300s
                            exit 1
                        fi
                    """
                }
            }
        }
    }
}
