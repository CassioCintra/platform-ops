def deployments = [
    'ms-auth': 'ms-auth',
    'ms-workspace-management': 'ms-workspace-management',
    'ms-feature-flags-management': 'ms-feature-flags',
    'ms-audit': 'ms-audit',
    'api-gateway': 'api-gateway',
]

def pipeline = new File('/config/service.Jenkinsfile').text
def nextVersionScript = new File('/config/next-version.sh').bytes.encodeBase64().toString()

deployments.each { service, deployment ->
    pipelineJob("${service}-dev") {
        description("Testa, constrói e publica a branch development do ${service} em dev")
        logRotator { numToKeep(20) }
        properties {
            disableConcurrentBuilds()
            pipelineTriggers { triggers { pollSCM { scmpoll_spec('H/2 * * * *') } } }
        }
        definition {
            cps {
                script("""\
                    def service = '${service}'
                    def deployment = '${deployment}'
                    def branch = 'development'
                    def namespace = 'switchboard-dev'
                    def release = false
                    def nextVersionScript = ''
                """.stripIndent() + pipeline)
                sandbox()
            }
        }
    }
    pipelineJob("${service}-release") {
        description("Testa a main do ${service}, publica a versão no Docker Hub, cria a tag e atualiza prod")
        logRotator { numToKeep(20) }
        properties {
            disableConcurrentBuilds()
            pipelineTriggers { triggers { pollSCM { scmpoll_spec('H/2 * * * *') } } }
        }
        definition {
            cps {
                script("""\
                    def service = '${service}'
                    def deployment = '${deployment}'
                    def branch = 'main'
                    def namespace = 'switchboard'
                    def release = true
                    def nextVersionScript = '${nextVersionScript}'
                """.stripIndent() + pipeline)
                sandbox()
            }
        }
    }
}
