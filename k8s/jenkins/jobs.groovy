def deployments = [
    'ms-auth': 'ms-auth',
    'ms-workspace-management': 'ms-workspace-management',
    'ms-feature-flags-management': 'ms-feature-flags',
    'ms-audit': 'ms-audit',
    'api-gateway': 'api-gateway',
]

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
                script("def service = '${service}'\ndef deployment = '${deployment}'\n" +
                    new File('/config/dev.Jenkinsfile').text)
                sandbox()
            }
        }
    }
}
