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
]

def deployScript = new File('/config/deploy-service.sh').bytes.encodeBase64().toString()
def devJobsEnabled = false
def pipeline = "def deployScript = '${deployScript}'\n" + new File('/config/service.Jenkinsfile').text
def nextVersionScript = new File('/config/next-version.sh').bytes.encodeBase64().toString()

services.each { service, settings ->
    pipelineJob("${service}-dev") {
        description("Testa a development do ${service}, publica a imagem <próxima versão>-dev.<n> no Docker Hub e atualiza dev")
        disabled(!devJobsEnabled)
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
                    def branch = 'development'
                    def namespace = 'switchboard-dev'
                    def release = false
                    def nextVersionScript = '${nextVersionScript}'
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
                    def deployment = '${settings.deployment}'
                    def toolchainImage = '${settings.toolchain.image}'
                    def testCommand = '${settings.toolchain.test}'
                    def testReport = '${settings.toolchain.report}'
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

def deployments = services.collect { service, settings -> "'${service}': '${settings.deployment}'" }.join(', ')
pipelineJob('deploy') {
    description('Leva a um ambiente uma versão já publicada de um serviço, com as variáveis da branch do ambiente (main em prod, development em dev). Sem versão, reaplica a que está rodando.')
    logRotator { numToKeep(50) }
    parameters {
        choiceParam('ENVIRONMENT', ['prod', 'dev'], 'Ambiente')
        choiceParam('SERVICE', services.keySet() as List, 'Serviço')
        stringParam('VERSION', '', 'Versão publicada: 0.4.0 (prod e dev) ou 0.5.0-dev.3 (só dev). Vazio: a que está rodando.')
    }
    properties { disableConcurrentBuilds() }
    definition {
        cps {
            script("""\
                def deployments = [${deployments}]
                def deployScript = '${deployScript}'
            """.stripIndent() + new File('/config/deploy.Jenkinsfile').text)
            sandbox()
        }
    }
}
