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
                    def version = (params.VERSION ?: '').trim()
                    if (version && !(version ==~ /\d+\.\d+\.\d+/)) {
                        error("Versão inválida: '${version}'. Use o formato 0.4.0.")
                    }
                    if (!version) {
                        container('kubectl') {
                            def running = sh(
                                script: "kubectl -n switchboard get deployment ${deployment} -o jsonpath='{.spec.template.spec.containers[0].image}'",
                                returnStdout: true,
                            ).trim()
                            version = running.tokenize(':').last()
                        }
                    }
                    git(url: "https://github.com/CassioCintra/${service}.git", branch: 'main')
                    if (!sh(script: "git tag --list v${version}", returnStdout: true).trim()) {
                        error("A versão ${version} do ${service} não foi publicada (sem a tag v${version}).")
                    }
                    currentBuild.description = "${service} ${version}"
                    writeFile(file: "${env.WORKSPACE_TMP}/deploy-service.sh", text: deployScript, encoding: 'Base64')
                    container('kubectl') {
                        sh "sh \"\$WORKSPACE_TMP/deploy-service.sh\" switchboard ${deployment} ${service} cassiocintra/${service}:${version} prod"
                    }
                    currentBuild.description = "${service} ${readFile('deploy-result.txt').trim()}"
                }
            }
        }
    }
}
