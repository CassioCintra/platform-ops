def environments = [
    prod: [namespace: 'switchboard', branch: 'main', versions: /\d+\.\d+\.\d+/],
    dev: [namespace: 'switchboard-dev', branch: 'development', versions: /\d+\.\d+\.\d+(-dev\.\d+)?/],
]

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
                    def target = environments[params.ENVIRONMENT]
                    def service = params.SERVICE
                    def deployment = deployments[service]
                    def version = (params.VERSION ?: '').trim()
                    if (version && !(version ==~ target.versions)) {
                        error("Versão inválida para ${params.ENVIRONMENT}: '${version}'. Use 0.4.0${params.ENVIRONMENT == 'dev' ? ' ou 0.5.0-dev.3' : ''}.")
                    }
                    container('kubectl') {
                        def running = sh(
                            script: "kubectl -n ${target.namespace} get deployment ${deployment} -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true",
                            returnStdout: true,
                        ).trim()
                        if (!running) {
                            error("O ambiente ${params.ENVIRONMENT} não está disponível, ou o ${service} não roda nele.")
                        }
                        if (!version) {
                            version = running.tokenize(':').last()
                            if (!(version ==~ target.versions)) {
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
                    currentBuild.description = "${params.ENVIRONMENT} · ${service} ${version}"
                    git(url: "https://github.com/CassioCintra/${service}.git", branch: target.branch)
                    writeFile(file: "${env.WORKSPACE_TMP}/deploy-service.sh", text: deployScript, encoding: 'Base64')
                    container('kubectl') {
                        sh "sh \"\$WORKSPACE_TMP/deploy-service.sh\" ${target.namespace} ${deployment} ${service} cassiocintra/${service}:${version} ${params.ENVIRONMENT}"
                    }
                    currentBuild.description = "${params.ENVIRONMENT} · ${service} ${readFile('deploy-result.txt').trim()}"
                }
            }
        }
    }
}
