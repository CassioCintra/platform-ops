def java = [
    image: 'eclipse-temurin:25-jdk-noble',
    test: './mvnw -B -ntp verify',
    report: 'target/surefire-reports/*.xml',
]
def node = [
    image: 'node:26-slim',
    test: 'npm ci --ignore-scripts --no-audit --no-fund && CI=true npm run verify',
    report: 'reports/junit.xml',
]
def services = [
    'ms-auth': [deployment: 'ms-auth', toolchain: java],
    'ms-workspace-management': [deployment: 'ms-workspace-management', toolchain: java],
    'ms-feature-flags-management': [deployment: 'ms-feature-flags', toolchain: java],
    'ms-audit': [deployment: 'ms-audit', toolchain: java],
    'api-gateway': [deployment: 'api-gateway', toolchain: java],
    'bff-dashboard': [deployment: 'bff-dashboard', toolchain: node],
    'front-dashboard': [deployment: 'front-dashboard', toolchain: node],
    'ai-triage': [deployment: 'ai-triage', toolchain: java, namespace: 'jenkins'],
]

def deployScript = new File('/config/deploy-service.sh').bytes.encodeBase64().toString()
def pipeline = "def deployScript = '${deployScript}'\n" + new File('/config/service.Jenkinsfile').text
def nextVersionScript = new File('/config/next-version.sh').bytes.encodeBase64().toString()

services.each { service, settings ->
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
                    def deployment = '${settings.deployment}'
                    def toolchainImage = '${settings.toolchain.image}'
                    def testCommand = '${settings.toolchain.test}'
                    def testReport = '${settings.toolchain.report}'
                    def branch = 'main'
                    def namespace = '${settings.namespace ?: 'switchboard'}'
                    def nextVersionScript = '${nextVersionScript}'
                """.stripIndent() + pipeline)
                sandbox()
            }
        }
    }
}

def deployments = services.collect { service, settings -> "'${service}': '${settings.deployment}'" }.join(', ')
def namespaces = services.collect { service, settings -> "'${service}': '${settings.namespace ?: 'switchboard'}'" }.join(', ')
pipelineJob('deploy') {
    description('Leva a prod uma versão já publicada de um serviço, com as variáveis da main. Sem versão, reaplica a que está rodando.')
    logRotator { numToKeep(50) }
    parameters {
        choiceParam('SERVICE', services.keySet() as List, 'Serviço')
        stringParam('VERSION', '', 'Versão publicada, como 0.4.0. Vazio: a que está rodando.')
    }
    properties { disableConcurrentBuilds() }
    definition {
        cps {
            script("""\
                def deployments = [${deployments}]
                def namespaces = [${namespaces}]
                def deployScript = '${deployScript}'
            """.stripIndent() + new File('/config/deploy.Jenkinsfile').text)
            sandbox()
        }
    }
}
