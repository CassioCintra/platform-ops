def image = ''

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
                            def source = git(url: "https://github.com/CassioCintra/${service}.git", branch: 'development')
                            image = "switchboard-registry:5000/${service}:${source.GIT_COMMIT.take(7)}"
                            currentBuild.description = source.GIT_COMMIT.take(7)
                        }
                        container('docker') {
                            sh 'timeout 60 sh -c "until docker info >/dev/null 2>&1; do sleep 1; done"'
                        }
                    }
                }
                stage('Test') {
                    steps {
                        container('jdk') { sh './mvnw -B -ntp verify' }
                    }
                    post {
                        always { junit 'target/surefire-reports/*.xml' }
                    }
                }
                stage('Image') {
                    steps {
                        container('docker') {
                            sh "docker build -t ${image} ."
                            sh "docker push ${image}"
                            sh "docker image rm ${image}"
                        }
                    }
                }
            }
        }
        stage('Deploy') {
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
                        kubectl -n switchboard-dev set image deployment/${deployment} app=${image}
                        if ! kubectl -n switchboard-dev rollout status deployment/${deployment} --timeout=300s; then
                            kubectl -n switchboard-dev rollout undo deployment/${deployment}
                            kubectl -n switchboard-dev rollout status deployment/${deployment} --timeout=300s
                            exit 1
                        fi
                    """
                }
            }
        }
    }
}
