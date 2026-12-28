def publishedVersion = /\d+\.\d+\.\d+/

pipeline {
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
    options {
        timestamps()
        timeout(time: 15, unit: 'MINUTES')
        skipDefaultCheckout()
    }
    stages {
        stage('Deploy') {
            steps {
                script {
                    def service = params.SERVICE
                    def deployment = deployments[service]
                    def namespace = namespaces[service]
                    def version = (params.VERSION ?: '').trim()
                    if (version && !(version ==~ publishedVersion)) {
                        error("Versão inválida: '${version}'. Use o formato 0.4.0.")
                    }
                    container('kubectl') {
                        def running = sh(
                            script: "kubectl -n ${namespace} get deployment ${deployment} -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true",
                            returnStdout: true,
                        ).trim()
                        if (!running) {
                            error("O ${service} não está rodando no cluster.")
                        }
                        if (!version) {
                            version = running.tokenize(':').last()
                            if (!(version ==~ publishedVersion)) {
                                error("A versão que está rodando (${running}) não é uma versão publicada. Informe a versão.")
                            }
                        }
                        def published = sh(
                            script: "wget -q --spider https://hub.docker.com/v2/repositories/cassiocintra/${service}/tags/${version}/",
                            returnStatus: true,
                        ) == 0
                        if (!published) {
                            error("A versão ${version} do ${service} não foi publicada no Docker Hub.")
                        }
                    }
                    currentBuild.description = "${service} ${version}"
                    git(url: "https://github.com/CassioCintra/${service}.git", branch: 'main')
                    writeFile(file: "${env.WORKSPACE_TMP}/deploy-service.sh", text: deployScript, encoding: 'Base64')
                    container('kubectl') {
                        sh "sh \"\$WORKSPACE_TMP/deploy-service.sh\" ${namespace} ${deployment} ${service} cassiocintra/${service}:${version}"
                    }
                    currentBuild.description = "${service} ${readFile('deploy-result.txt').trim()}"
                }
            }
            post {
                failure { archiveArtifacts(artifacts: 'rollback-triage.json', allowEmptyArchive: true) }
            }
        }
    }
}
