# Jogo da Forca Distribuído

## Sistemas Distribuídos — 2026

---

## Índice

1. [Visão Geral](#1-visão-geral)
2. [Arquitetura do Sistema](#2-arquitetura-do-sistema)
3. [Requisitos](#3-requisitos)
4. [Como Executar](#4-como-executar)
5. [Executando em Múltiplas Máquinas](#5-executando-em-múltiplas-máquinas)
6. [Funcionalidades Detalhadas](#6-funcionalidades-detalhadas)
7. [Protocolo de Comunicação](#7-protocolo-de-comunicação)
8. [Estrutura de Arquivos](#8-estrutura-de-arquivos)
9. [Cenários de Teste](#9-cenários-de-teste)
10. [Conceitos de Sistemas Distribuídos](#10-conceitos-de-sistemas-distribuídos)

---

## 1. Visão Geral

Sistema multiplayer do jogo da forca com arquitetura cliente-servidor distribuída.
Dois servidores (S1 e S2) funcionam de forma independente, cada um servindo
a interface web e gerenciando partidas via WebSocket. Os servidores se comunicam
entre si para sincronizar o ranking de jogadores.

**Tecnologias:**
- Python 3.10+ (única dependência — sem bibliotecas externas)
- WebSocket nativo (RFC 6455 implementado manualmente com asyncio)
- HTTP nativo para servir o frontend e endpoints de monitoramento
- JSON como formato de mensagens

**O que o sistema faz:**
- Permite que usuários joguem o jogo da forca pelo navegador
- Cada partida tem exatamente 2 jogadores
- Jogadores excedentes entram em uma fila de espera
- Se um servidor cair, o outro continua funcionando
- Clientes reconectam automaticamente ao servidor disponível

---

## 2. Arquitetura do Sistema

```
    ┌─────────────────┐         ┌─────────────────┐
    │   SERVIDOR S1   │◄──────► │   SERVIDOR S2   │
    │   Porta 8080    │  Gossip │   Porta 8081    │
    │                 │ (HTTP)  │                 │
    │  ┌───────────┐  │         │  ┌───────────┐  │
    │  │ HTTP Srv  │  │         │  │ HTTP Srv  │  │
    │  │ (frontend │  │         │  │ (frontend │  │
    │  │  + APIs)  │  │         │  │  + APIs)  │  │
    │  ├───────────┤  │         │  ├───────────┤  │
    │  │ WebSocket │  │         │  │ WebSocket │  │
    │  │ (jogo)    │  │         │  │ (jogo)    │  │
    │  ├───────────┤  │         │  ├───────────┤  │
    │  │ Salas     │  │         │  │ Salas     │  │
    │  │ Fila      │  │         │  │ Fila      │  │
    │  │ Ranking   │  │         │  │ Ranking   │  │
    │  └───────────┘  │         │  └───────────┘  │
    └────────┬────────┘         └────────┬────────┘
             │                           │
     ┌───────┴────────┐         ┌───────┴────────┐
     │   Navegador A  │         │   Navegador C  │
     │   Navegador B  │         │   Navegador D  │
     └────────────────┘         └────────────────┘
```

### Fluxo de Conexão

1. Usuário abre `http://localhost:8080` no navegador
2. O servidor HTTP serve o `index.html`
3. O JavaScript no navegador abre conexão WebSocket com o servidor
4. O servidor coloca o jogador em uma sala existente (se houver vaga) ou cria uma nova
5. Se já houver 2 jogadores, o novo entra na fila de espera
6. Quando 2 jogadores estão na mesma sala, o jogo começa

### Failover (Tolerância a Falhas)

- Se o servidor S1 cair durante uma partida, o cliente detecta a perda de conexão
- Automaticamente tenta reconectar ao S1
- Se S1 não responde, tenta conectar ao S2 (servidor alternativo)
- O processo tem até 6 tentativas com tempo crescente entre elas
- Se ambos estiverem offline, exibe mensagem ao usuário

### Sincronização entre Servidores (Gossip)

- A cada 4 segundos, cada servidor faz uma requisição HTTP ao parceiro
- Envia GET /metrics para verificar se o parceiro está vivo
- Envia POST /sync para sincronizar o ranking de jogadores
- Ranking usa estratégia "last-write-wins por jogador" (maior pontuação prevalece)

---

## 3. Requisitos

**Obrigatório:**
- **Python 3.10+** (recomendado: 20 ou superior)
  - Download: https://python.org

**Não é necessário:**
- Python (não é usado)
- pip install (zero dependências externas)
- Banco de dados (ranking salvo em arquivo JSON)

### Verificar se Python está instalado:

```bash
python --version
```

Deve retornar algo como `3.10.x` ou superior.

---

## 4. Como Executar

### 4.1 Em uma única máquina (para testar)

**Windows:**

1. Extraia o arquivo zip
2. Dê dois cliques em `INICIAR_Servidor_S1.bat`
3. Dê dois cliques em `INICIAR_Servidor_S2.bat`
4. Abra o navegador em `http://localhost:8080`
5. Abra outra aba em `http://localhost:8080` (ou `http://localhost:8081`)
6. Em cada aba, digite um apelido e clique "ENTRAR NO JOGO"

**Linux/macOS:**

```bash
chmod +x iniciar_servidores.sh
./iniciar_servidores.sh
```

Ou manualmente em dois terminais:

```bash
# Terminal 1
python server/server.py 8080 S1 8081

# Terminal 2
python server/server.py 8081 S2 8080
```

### 4.2 Parâmetros do servidor

```
python server/server.py <PORTA> <ID> <PORTA_PEER> [HOST_PEER]
```

| Parâmetro   | Descrição                          | Exemplo      |
|-------------|------------------------------------|--------------|
| PORTA       | Porta HTTP/WebSocket deste servidor | 8080         |
| ID          | Identificador do servidor          | S1           |
| PORTA_PEER  | Porta do servidor parceiro         | 8081         |
| HOST_PEER   | IP do servidor parceiro (opcional) | 192.168.1.20 |

---

## 5. Executando em Múltiplas Máquinas

### 5.1 Cenário: Duas máquinas na mesma rede

```
  Máquina A (IP: 192.168.1.10)         Máquina B (IP: 192.168.1.20)
  ┌───────────────────────────┐         ┌───────────────────────────┐
  │  Servidor S1 (porta 8080) │◄──────►│  Servidor S2 (porta 8080) │
  └───────────────────────────┘         └───────────────────────────┘
                │
      Jogadores acessam:
      http://192.168.1.10:8080
      http://192.168.1.20:8080
```

**Na Máquina A** (IP: 192.168.1.10):

```bash
python server/server.py 8080 S1 8080 192.168.1.20
```

**Na Máquina B** (IP: 192.168.1.20):

```bash
python server/server.py 8080 S2 8080 192.168.1.10
```

**Jogadores acessam:**
- `http://192.168.1.10:8080` (conecta ao S1)
- `http://192.168.1.20:8080` (conecta ao S2)

> **Nota:** Ambos os servidores podem usar a mesma porta (8080) porque
> estão em máquinas diferentes. O quarto parâmetro é o IP do parceiro.

### 5.2 Cenário: Mesma máquina, portas diferentes

```bash
# Servidor S1
python server/server.py 8080 S1 8081

# Servidor S2
python server/server.py 8081 S2 8080
```

### 5.3 Como descobrir o IP da máquina

**Windows:**
```bash
ipconfig
```
Procure "Endereço IPv4" na interface de rede ativa (ex: 192.168.1.10)

**Linux:**
```bash
hostname -I
```

**macOS:**
```bash
ipconfig getifaddr en0
```

### 5.4 Configuração do Firewall

Se outros dispositivos não conseguem acessar, pode ser necessário liberar a porta:

**Windows:**
```
Painel de Controle → Firewall do Windows → Configurações Avançadas →
Regras de Entrada → Nova Regra → Porta → TCP 8080 → Permitir
```

**Linux:**
```bash
sudo ufw allow 8080
```

### 5.5 Jogadores em celulares/outros dispositivos

Qualquer dispositivo na mesma rede Wi-Fi pode jogar:

1. Descubra o IP do computador que roda o servidor
2. No celular, abra o navegador e acesse `http://IP:8080`
3. O site detecta automaticamente o endereço do servidor

---

## 6. Funcionalidades Detalhadas

### 6.1 Jogo da Forca

- Palavras em português (100+ palavras)
- Dois jogadores se alternam para adivinhar letras
- Acertou: a letra é revelada na palavra (continua jogando)
- Errou: uma parte do corpo é adicionada à forca (passa a vez)
- **6 erros = derrota** (partes: cabeça, tronco, braço direito, braço esquerdo, perna direita, perna esquerda)
- Completou a palavra: o jogador que acertou a última letra vence

### 6.2 Fila de Espera

- Se 2 jogadores já estão jogando, o 3° entra na fila
- A posição na fila é exibida em tempo real
- Quando uma sala fica disponível, o primeiro da fila é promovido
- Novas salas são criadas automaticamente para cada par de jogadores

### 6.3 Chat

- Chat em tempo real entre os dois jogadores da sala
- Mensagens do sistema (início de jogo, erros, turnos) aparecem no chat
- Limite de 200 caracteres por mensagem

### 6.4 Ranking

- Persistente (salvo em `ranking.json` no servidor)
- Vitória = +3 pontos
- Sincronizado entre S1 e S2 via gossip
- Exibido no fim de cada partida e na aba "Ranking"

### 6.5 Latência

- Medida por ping/pong do protocolo WebSocket
- Indicadores coloridos:
  - 🟢 < 100ms (boa)
  - 🟡 100-300ms (média)
  - 🔴 > 300ms (alta — aviso exibido)
- Se o cliente não responde em 7 segundos, é desconectado

### 6.6 Monitoramento

Endpoints HTTP disponíveis em cada servidor:

| Endpoint    | Descrição                                |
|-------------|------------------------------------------|
| `/health`   | Status simples (ok/down)                 |
| `/status`   | Detalhes: salas, jogadores, fila         |
| `/metrics`  | Métricas: conexões, reconexões, uptime   |
| `/ranking`  | Top 20 jogadores                         |

Também acessíveis pela aba "Monitor" dentro do jogo.

### 6.7 Reconexão

- Se um jogador perder a conexão, tem **30 segundos** para reconectar
- O adversário vê um countdown visual
- Reconexão usa token único para voltar à mesma sala
- Se não reconectar em 30s, o adversário vence por W.O.

### 6.8 Failover

- Se o servidor atual cair, o cliente tenta automaticamente o outro
- Timeout de 5 segundos por tentativa
- Até 6 tentativas alternando entre servidores
- Se conseguir conectar ao servidor alternativo, o jogo continua
  (como nova partida, pois o estado do jogo é local ao servidor)

---

## 7. Protocolo de Comunicação

Todas as mensagens são JSON sobre WebSocket.

### Cliente → Servidor

| type         | campos             | descrição                    |
|--------------|--------------------|------------------------------|
| `nick`       | `nick`             | Define o apelido             |
| `guess`      | `letter`           | Tenta uma letra              |
| `chat`       | `text`             | Envia mensagem no chat       |
| `ping`       | `ts`               | Medição de latência          |
| `get_ranking`| —                  | Solicita ranking             |
| `get_metrics`| —                  | Solicita métricas            |

### Servidor → Cliente

| type                  | descrição                              |
|-----------------------|----------------------------------------|
| `welcome`             | Conexão aceita, sala atribuída         |
| `queue_position`      | Posição na fila de espera              |
| `queue_promoted`      | Saiu da fila, entrou em sala           |
| `start`               | Jogo iniciou (2 jogadores conectados)  |
| `state`               | Estado completo do jogo                |
| `turn`                | Indica de quem é a vez                 |
| `letter_hit`          | Letra acertada                         |
| `body_part`           | Parte do corpo adicionada (erro)       |
| `gameover`            | Fim de jogo (vitória/derrota/W.O.)     |
| `chat`                | Mensagem de chat                       |
| `pong`                | Resposta ao ping (latência)            |
| `latency_update`      | Latências de todos os jogadores        |
| `latency_warning`     | Aviso de latência alta                 |
| `opponent_disconnected`| Adversário desconectou                |
| `opponent_reconnected` | Adversário reconectou                 |
| `nick_update`         | Adversário mudou de nome               |
| `ranking`             | Dados do ranking                       |
| `metrics`             | Dados de monitoramento                 |
| `error`               | Mensagem de erro                       |

### Servidor ↔ Servidor (HTTP)

| Endpoint        | Método | Descrição                      |
|-----------------|--------|--------------------------------|
| `GET /metrics`  | GET    | Health check + métricas        |
| `POST /sync`    | POST   | Sincronização de ranking (JSON)|

---

## 8. Estrutura de Arquivos

```
forca-v2/
├── server/
│   ├── server.py         # Servidor Python (HTTP + WebSocket + lógica do jogo)
│   └── ranking.json      # Ranking persistente (criado automaticamente)
├── client/
│   └── index.html        # Frontend completo (HTML + CSS + JS em um único arquivo)
├── INICIAR_Servidor_S1.bat   # Atalho Windows para S1
├── INICIAR_Servidor_S2.bat   # Atalho Windows para S2
├── iniciar_servidores.sh     # Script Linux/macOS para ambos
└── DOCUMENTACAO.md           # Este arquivo
```

---

## 9. Cenários de Teste

### 9.1 Teste Básico (2 jogadores)

1. Inicie S1 e S2
2. Abra duas abas em `http://localhost:8080`
3. Digite apelidos diferentes e entre no jogo
4. Jogue normalmente, alternando letras

### 9.2 Teste de Escalabilidade (múltiplas salas)

1. Abra 4 abas (jogadores A, B, C, D)
2. A e B entram → formam sala 1
3. C entra → vai para nova sala, aguarda D
4. D entra → forma sala 2
5. Verifique em `/status` que há 2 salas ativas

### 9.3 Teste de Fila de Espera

1. Abra 3 abas
2. Jogador 1 e 2 entram e começam a jogar
3. Jogador 3 entra → vê "Posição 1 da fila"
4. Quando o jogo de 1 e 2 terminar, jogador 3 é promovido

### 9.4 Teste de Reconexão

1. Inicie um jogo entre 2 jogadores
2. Feche a aba de um jogador
3. O adversário vê "Adversário desconectou — 30s..."
4. Reabra uma aba no mesmo servidor em menos de 30s
   (Nota: a reconexão automática funciona se a conexão WebSocket cair
   sem fechar o navegador)
5. Se passar de 30s, o adversário vence por W.O.

### 9.5 Teste de Failover

1. Inicie S1 e S2
2. Conecte ao S1 e comece um jogo
3. Feche o terminal do S1 (Ctrl+C)
4. O cliente exibe "Reconectando..."
5. Após alguns segundos, conecta automaticamente ao S2
6. O jogador entra como novo na fila do S2

### 9.6 Teste de Ranking

1. Jogue algumas partidas
2. Verifique o ranking na aba "Ranking" ou em `/ranking`
3. Feche S1, abra S2 → ranking está sincronizado

### 9.7 Teste em Duas Máquinas

1. Na máquina A: `python server/server.py 8080 S1 8080 IP_DA_MAQUINA_B`
2. Na máquina B: `python server/server.py 8080 S2 8080 IP_DA_MAQUINA_A`
3. Acesse de qualquer dispositivo na rede

---

## 10. Conceitos de Sistemas Distribuídos

| Conceito                   | Implementação no projeto                                       |
|----------------------------|----------------------------------------------------------------|
| **Comunicação via Socket** | WebSocket RFC 6455 implementado manualmente sobre TCP          |
| **Escalabilidade**         | Criação automática de salas; fila de espera para excedentes    |
| **Redundância**            | Dois servidores independentes (S1 e S2)                        |
| **Disponibilidade**        | Failover automático no cliente entre S1 e S2                   |
| **Sincronização**          | Gossip protocol para ranking (HTTP POST /sync a cada 4s)      |
| **Tolerância a Falhas**    | Reconexão com token (30s); failover entre servidores           |
| **Monitoramento**          | Endpoints /health, /status, /metrics; aba Monitor no frontend  |
| **Latência**               | Ping/pong WebSocket com medição em ms e alertas visuais        |
| **Consistência**           | Ranking usa "maior pontuação prevalece" na sincronização       |
| **Detecção de Falhas**     | Heartbeat por ping/pong (timeout 7s); gossip entre servidores  |
| **Transparência**          | Cliente se conecta sem saber detalhes internos da arquitetura  |

---

## Troubleshooting

**"node não é reconhecido como comando"**
→ Instale o Python em https://python.org e reinicie o terminal.

**"EADDRINUSE: porta já está em uso"**
→ Outro programa está usando a porta. Feche-o ou use outra porta:
`python server/server.py 9090 S1 9091`

**Site não carrega de outro dispositivo na rede**
→ Verifique o firewall. No Windows: Configurações → Firewall → permitir porta 8080.

**Jogadores não se encontram (ficam esperando)**
→ Os dois devem estar conectados ao MESMO servidor. Verifique se ambos
acessam o mesmo IP e porta.

**Ranking não sincroniza entre servidores**
→ Verifique se ambos os servidores estão rodando e acessíveis entre si.
Veja a aba "Monitor" para confirmar que o peer está online.
