#!/usr/bin/env python3
"""
JOGO DA FORCA DISTRIBUÍDO — Servidor Python
=============================================
Zero dependências externas. WebSocket RFC 6455 nativo.

Recursos:
 - Dois jogadores por sala, fila de espera automática
 - Ping/pong para medição de latência
 - Chat em tempo real
 - Ranking persistente sincronizado entre servidores (gossip)
 - Reconexão com token (30s de janela)
 - Monitoramento: /health /status /metrics /ranking
 - Failover automático no cliente
 - 6 partes do corpo: cabeça, tronco, MSDir, MSEsq, MIDir, MIEsq

Uso:
  python server.py 8080 S1 8081
  python server.py 8081 S2 8080
"""

import asyncio
import hashlib
import base64
import struct
import json
import os
import sys
import time
import secrets
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

# ── Args ────────────────────────────────────────────────────────────────────
PORT      = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
SERVER_ID = sys.argv[2] if len(sys.argv) > 2 else 'S1'
PEER_PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8081
PEER_HOST = sys.argv[4] if len(sys.argv) > 4 else 'localhost'

# ── Constantes ──────────────────────────────────────────────────────────────
PING_INTERVAL  = 4.0
PING_TIMEOUT   = 7.0
HIGH_LATENCY   = 300
GOSSIP_SEC     = 4.0
RECONNECT_SEC  = 30.0
WS_MAGIC       = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
CLIENT_DIR     = Path(__file__).parent.parent / 'client'
RANK_FILE      = Path(__file__).parent / 'ranking.json'

MIME = {'.html': 'text/html', '.js': 'text/javascript', '.css': 'text/css',
        '.json': 'application/json', '.png': 'image/png', '.svg': 'image/svg+xml'}

# ── Banco de palavras ───────────────────────────────────────────────────────
WORDS = [
    'ABACAXI','BORBOLETA','CACHOEIRA','DINOSSAURO','ELEFANTE','FLAMINGO',
    'GIRASSOL','HORIZONTE','IGUANA','JACARANDA','LEOPARDO','MONTANHA',
    'NUVEM','ORQUESTRA','PALMEIRA','RINOCERONTE','SERPENTE','TARTARUGA',
    'URUCUM','VENTANIA','ZEBRA','ACEROLA','BAMBU','CAPIVARA','DOURADO',
    'COMPUTADOR','FILOSOFIA','FOTOSSINTESE','GRAVIDADE','HIPOPOTAMO',
    'INFINITO','KILOMETRO','MICROONDAS','NUCLEO','OSMOSE','PERIODICO',
    'QUANTICA','SABEDORIA','TELESCOPIO','UNIVERSIDADE','VACINA','ZOOLOGIA',
    'ALGORITMO','BINARIO','CIRCUITO','DEMOCRACIA','EQUILIBRIO','FESTIVIDADE',
    'GEOMETRIA','HARMONIA','INTELIGENCIA','JUVENTUDE','LUMINOSIDADE','MELODIA',
    'NEBULOSA','OTIMISMO','PATRIMONIO','SOCIEDADE','TRAJETORIA','UTOPIA',
    'VOCABULARIO','ABOBORA','BERINJELA','CANJICA','ESPECIARIA','GOIABADA',
    'HORTALICA','INHAME','JABUTICABA','KIWI','LIMONADA','MARACUJA',
    'NECTARINA','OMELETE','PAMONHA','QUEIJO','RAPADURA','SORVETE','TAMARINDO',
    'AMAZONIA','BRASILIA','CONTINENTE','DESERTO','ESTEPE','FLORESTA',
    'GEODESIA','HEMISFERIO','JUAZEIRO','MERIDIANO','OCEANO','PANTANAL',
    'ROCHEDO','SAVANA','TUNDRA','QUILOMBO','CRIPTOGRAFIA','SERVIDOR',
    'PROTOCOLO','ESCALABILIDADE','SINCRONIZACAO','REDUNDANCIA',
]

BODY_PARTS = [
    'Cabeça', 'Tronco', 'Membro Sup. Direito',
    'Membro Sup. Esquerdo', 'Membro Inf. Direito', 'Membro Inf. Esquerdo'
]


def random_word():
    return secrets.choice(WORDS)


# ── WebSocket RFC 6455 ──────────────────────────────────────────────────────

def ws_accept_key(key: str) -> str:
    h = hashlib.sha1((key + WS_MAGIC).encode()).digest()
    return base64.b64encode(h).decode()


def ws_encode_frame(data: bytes, opcode: int = 0x81) -> bytes:
    """Codifica um frame WebSocket (servidor → cliente, sem máscara)."""
    length = len(data)
    if length < 126:
        header = struct.pack('!BB', opcode, length)
    elif length < 65536:
        header = struct.pack('!BBH', opcode, 126, length)
    else:
        header = struct.pack('!BBQ', opcode, 127, length)
    return header + data


def ws_encode_text(text: str) -> bytes:
    return ws_encode_frame(text.encode('utf-8'), 0x81)


def ws_encode_ping(data: bytes = b'') -> bytes:
    return ws_encode_frame(data, 0x89)


def ws_encode_pong(data: bytes = b'') -> bytes:
    return ws_encode_frame(data, 0x8A)


def ws_decode_frames(buf: bytes):
    """Decodifica frames WebSocket do buffer. Retorna (frames, remaining)."""
    frames = []
    while len(buf) >= 2:
        opcode = buf[0] & 0x0F
        masked = bool(buf[1] & 0x80)
        length = buf[1] & 0x7F
        offset = 2

        if length == 126:
            if len(buf) < 4: break
            length = struct.unpack('!H', buf[2:4])[0]
            offset = 4
        elif length == 127:
            if len(buf) < 10: break
            length = struct.unpack('!Q', buf[2:10])[0]
            offset = 10

        if masked:
            offset += 4

        if len(buf) < offset + length:
            break

        if masked:
            mask = buf[offset - 4:offset]
            payload = bytearray(length)
            for i in range(length):
                payload[i] = buf[offset + i] ^ mask[i % 4]
            payload = bytes(payload)
        else:
            payload = buf[offset:offset + length]

        if opcode == 0x8:
            frames.append(('close', b''))
        elif opcode == 0x9:
            frames.append(('ping', payload))
        elif opcode == 0xA:
            frames.append(('pong', payload))
        elif opcode in (0x1, 0x0):
            frames.append(('text', payload.decode('utf-8', errors='replace')))

        buf = buf[offset + length:]

    return frames, buf


# ── Ranking persistente ─────────────────────────────────────────────────────

def load_ranking() -> dict:
    try:
        return json.loads(RANK_FILE.read_text('utf-8'))
    except Exception:
        return {}


def save_ranking(data: dict):
    try:
        RANK_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), 'utf-8')
    except Exception:
        pass


def add_rank(nick: str, won: bool) -> dict:
    r = load_ranking()
    if nick not in r:
        r[nick] = {'nick': nick, 'wins': 0, 'losses': 0, 'games': 0, 'points': 0}
    r[nick]['games'] += 1
    if won:
        r[nick]['wins'] += 1
        r[nick]['points'] += 3
    else:
        r[nick]['losses'] += 1
    save_ranking(r)
    return r


def top_ranking(n: int = 10) -> list:
    data = load_ranking()
    return sorted(data.values(), key=lambda x: (-x['points'], -x['wins']))[:n]


# ── Métricas ────────────────────────────────────────────────────────────────

metrics = {
    'startedAt': time.time(),
    'totalConns': 0,
    'totalGames': 0,
    'totalReconn': 0,
    'disconnects': 0,
    'timeouts': 0,
}

# ── Estado global ───────────────────────────────────────────────────────────

rooms: dict[str, 'Room'] = {}
players: dict[int, 'PlayerMeta'] = {}    # id(writer) → meta
wait_queue: list['PlayerMeta'] = []
pending_reconn: dict[str, dict] = {}     # token → {room_id, player_idx, nick, task}
room_seq = 0
peer_online = False
peer_status = None


# ── Classes ─────────────────────────────────────────────────────────────────

class PlayerMeta:
    def __init__(self, writer: asyncio.StreamWriter, nick: str, token: str):
        self.writer = writer
        self.nick = nick
        self.token = token
        self.latency: Optional[float] = None
        self.ping_sent_at: float = 0
        self.ping_task: Optional[asyncio.Task] = None
        self.connected_at: float = time.time()
        self.room_id: Optional[str] = None
        self.player_idx: int = 0
        self.in_queue: bool = False
        self.alive: bool = True

    @property
    def id(self):
        return id(self.writer)

    def send(self, obj: dict):
        if self.writer and not self.writer.is_closing():
            try:
                self.writer.write(ws_encode_text(json.dumps(obj, ensure_ascii=False)))
            except Exception:
                pass


class Room:
    def __init__(self, room_id: str):
        self.id = room_id
        self.players: list[Optional[PlayerMeta]] = []
        self.word = random_word()
        self.guessed: set[str] = set()
        self.hits: set[str] = set()
        self.misses: set[str] = set()
        self.errors = 0
        self.max_err = 6
        self.turn = 0
        self.over = False
        self.started = False
        self.nicks = ['Jogador1', 'Jogador2']
        self.tokens = [None, None]

    def masked(self) -> str:
        return ' '.join(c if c in self.hits else '_' for c in self.word)

    def latencies(self) -> list:
        result = []
        for i, p in enumerate(self.players):
            if p:
                result.append({
                    'player': i, 'nick': self.nicks[i],
                    'latency': p.latency,
                    'connected': p.alive and p.writer and not p.writer.is_closing()
                })
            else:
                result.append({
                    'player': i, 'nick': self.nicks[i],
                    'latency': None, 'connected': False
                })
        return result

    def status(self) -> dict:
        return {
            'type': 'state', 'room': self.id, 'masked': self.masked(),
            'errors': self.errors, 'maxErr': self.max_err,
            'hits': sorted(self.hits), 'misses': sorted(self.misses),
            'guessed': sorted(self.guessed),
            'bodyParts': BODY_PARTS[:self.errors],
            'turn': self.turn, 'over': self.over,
            'players': sum(1 for p in self.players if p),
            'nicks': self.nicks, 'latencies': self.latencies()
        }

    def broadcast(self, obj: dict):
        for p in self.players:
            if p:
                p.send(obj)

    def guess(self, idx: int, letter: str) -> dict:
        if self.over:
            return {'error': 'Jogo encerrado.'}
        if not self.started:
            return {'error': 'Aguardando adversário.'}
        if idx != self.turn:
            return {'error': 'Não é sua vez.'}
        letter = letter.upper()
        if len(letter) != 1 or not letter.isalpha():
            return {'error': 'Letra inválida.'}
        if letter in self.guessed:
            return {'error': 'Letra já tentada.'}

        self.guessed.add(letter)

        if letter in self.word:
            self.hits.add(letter)
            if all(c in self.hits for c in self.word):
                self.over = True
                return {'event': 'win', 'winner': idx, 'letter': letter}
            return {'event': 'hit', 'letter': letter}
        else:
            self.misses.add(letter)
            self.errors += 1
            part = BODY_PARTS[self.errors - 1] if self.errors <= 6 else None
            if self.errors >= self.max_err:
                self.over = True
                return {'event': 'lose', 'part': part, 'letter': letter}
            self.turn = 1 - self.turn
            return {'event': 'miss', 'letter': letter, 'part': part}

    def player_count(self) -> int:
        return sum(1 for p in self.players if p)


# ── Fila de espera ──────────────────────────────────────────────────────────

def broadcast_queue():
    for i, p in enumerate(wait_queue):
        p.send({
            'type': 'queue_position', 'position': i + 1,
            'total': len(wait_queue),
            'message': f'Posição {i + 1} de {len(wait_queue)} na fila.'
        })


def promote_from_queue():
    while wait_queue:
        promoted = False
        for room in rooms.values():
            if room.player_count() == 1 and not room.over and not room.started:
                if not wait_queue:
                    break
                p = wait_queue.pop(0)
                if not p.alive:
                    broadcast_queue()
                    continue
                room.players.append(p)
                p.room_id = room.id
                p.player_idx = 1
                p.in_queue = False
                room.started = True
                room.nicks[1] = p.nick
                room.tokens[1] = p.token
                p.send({
                    'type': 'queue_promoted', 'room': room.id,
                    'player': 1, 'token': room.tokens[1],
                    'message': f'Vaga encontrada! Você entrou na sala {room.id}.'
                })
                room.broadcast({'type': 'start', 'message': 'Dois jogadores conectados! O jogo começou.'})
                room.broadcast(room.status())
                room.broadcast({'type': 'turn', 'player': room.turn,
                                'message': f'É a vez de {room.nicks[room.turn]}.'})
                broadcast_queue()
                promoted = True
                break
        if not promoted:
            break


def join_room(p: PlayerMeta) -> Optional[Room]:
    global room_seq
    # Procura sala com 1 jogador esperando
    for room in rooms.values():
        if room.player_count() == 1 and not room.over and not room.started:
            room.players.append(p)
            p.room_id = room.id
            p.player_idx = 1
            p.in_queue = False
            room.started = True
            return room

    # Se não há ninguém na fila, cria nova sala
    if not wait_queue:
        room_seq += 1
        rid = f'{SERVER_ID}-SALA-{room_seq}'
        room = Room(rid)
        room.players.append(p)
        p.room_id = rid
        p.player_idx = 0
        p.in_queue = False
        rooms[rid] = room
        metrics['totalGames'] += 1
        return room

    # Senão, entra na fila
    p.in_queue = True
    wait_queue.append(p)
    broadcast_queue()
    return None


# ── Reconexão ───────────────────────────────────────────────────────────────

def schedule_reconnect(room_id: str, player_idx: int):
    room = rooms.get(room_id)
    if not room or room.over:
        return
    token = secrets.token_hex(16)
    room.tokens[player_idx] = token

    # Avisa adversário
    opp_idx = 1 - player_idx
    if opp_idx < len(room.players) and room.players[opp_idx]:
        room.players[opp_idx].send({
            'type': 'opponent_disconnected', 'countdown': 30,
            'message': f'{room.nicks[player_idx]} desconectou. Aguardando reconexão (30s)...'
        })

    async def timeout_task():
        await asyncio.sleep(RECONNECT_SEC)
        pending_reconn.pop(token, None)
        r = rooms.get(room_id)
        if not r or r.over:
            return
        r.over = True
        wi = 1 - player_idx
        add_rank(r.nicks[wi], True)
        add_rank(r.nicks[player_idx], False)
        sync_ranking_fire()
        if wi < len(r.players) and r.players[wi]:
            r.players[wi].send({
                'type': 'gameover', 'result': 'win_by_disconnect',
                'winner': wi, 'word': r.word,
                'ranking': top_ranking(10),
                'message': f'{r.nicks[player_idx]} não voltou. {r.nicks[wi]} venceu por W.O.!'
            })
        rooms.pop(room_id, None)
        promote_from_queue()

    task = asyncio.ensure_future(timeout_task())
    pending_reconn[token] = {
        'roomId': room_id, 'playerIdx': player_idx,
        'nick': room.nicks[player_idx], 'task': task
    }
    log(f'Reconexão aberta para {room.nicks[player_idx]} (30s)')


# ── Ping / Latência ─────────────────────────────────────────────────────────

async def ping_loop(meta: PlayerMeta):
    """Envia pings periódicos e detecta timeout."""
    try:
        while meta.alive and meta.writer and not meta.writer.is_closing():
            await asyncio.sleep(PING_INTERVAL)
            if not meta.alive:
                break
            meta.ping_sent_at = time.time() * 1000
            try:
                meta.writer.write(ws_encode_ping())
                await meta.writer.drain()
            except Exception:
                break

            # Espera pong ou timeout
            await asyncio.sleep(PING_TIMEOUT / 1000 * 2)
            # Timeout é tratado pela ausência de pong no handler
    except asyncio.CancelledError:
        pass


# ── Gossip / Sincronização ──────────────────────────────────────────────────

def sync_ranking_fire():
    """Envia ranking ao peer (fire-and-forget)."""
    asyncio.ensure_future(_sync_ranking())


async def _sync_ranking():
    global peer_online, peer_status
    try:
        body = json.dumps(load_ranking()).encode('utf-8')
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(PEER_HOST, PEER_PORT), timeout=3
        )
        req = (
            f'POST /sync HTTP/1.1\r\n'
            f'Host: {PEER_HOST}:{PEER_PORT}\r\n'
            f'Content-Type: application/json\r\n'
            f'Content-Length: {len(body)}\r\n'
            f'Connection: close\r\n\r\n'
        ).encode() + body
        writer.write(req)
        await writer.drain()
        writer.close()
    except Exception:
        pass


async def gossip_loop():
    """Verifica saúde do peer e sincroniza ranking periodicamente."""
    global peer_online, peer_status
    while True:
        await asyncio.sleep(GOSSIP_SEC)
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(PEER_HOST, PEER_PORT), timeout=3
            )
            req = (
                f'GET /metrics HTTP/1.1\r\n'
                f'Host: {PEER_HOST}:{PEER_PORT}\r\n'
                f'Connection: close\r\n\r\n'
            ).encode()
            writer.write(req)
            await writer.drain()
            response = await asyncio.wait_for(reader.read(8192), timeout=3)
            writer.close()

            # Parse HTTP response body
            parts = response.decode('utf-8', errors='replace').split('\r\n\r\n', 1)
            if len(parts) > 1:
                info = json.loads(parts[1])
                if not peer_online:
                    log(f'Peer voltou online.')
                peer_online = True
                peer_status = info
                sync_ranking_fire()
        except Exception:
            if peer_online:
                log('Peer offline.')
            peer_online = False
            peer_status = None


# ── HTTP Handler ────────────────────────────────────────────────────────────

def http_response(status: int, body: str, content_type: str = 'application/json') -> bytes:
    body_bytes = body.encode('utf-8')
    return (
        f'HTTP/1.1 {status} OK\r\n'
        f'Content-Type: {content_type}\r\n'
        f'Content-Length: {len(body_bytes)}\r\n'
        f'Access-Control-Allow-Origin: *\r\n'
        f'Connection: close\r\n\r\n'
    ).encode() + body_bytes


def handle_http(method: str, path: str, body: str) -> bytes:
    if path == '/health':
        return http_response(200, json.dumps({
            'status': 'ok', 'server': SERVER_ID, 'ts': time.time()
        }))

    if path == '/status':
        return http_response(200, json.dumps({
            'server': SERVER_ID, 'port': PORT, 'peerOnline': peer_online,
            'uptime': int(time.time() - metrics['startedAt']),
            'rooms': len(rooms), 'players': len(players),
            'queue': len(wait_queue),
            'details': [{
                'id': r.id, 'players': r.player_count(),
                'started': r.started, 'over': r.over,
                'errors': r.errors, 'masked': r.masked(), 'nicks': r.nicks
            } for r in rooms.values()]
        }, indent=2, ensure_ascii=False))

    if path == '/metrics':
        return http_response(200, json.dumps({
            'server': SERVER_ID,
            'uptime': int(time.time() - metrics['startedAt']),
            **metrics, 'activeRooms': len(rooms),
            'activePlayers': len(players), 'queue': len(wait_queue),
            'peerOnline': peer_online, 'peerStatus': peer_status
        }, indent=2, ensure_ascii=False))

    if path == '/ranking':
        return http_response(200, json.dumps(top_ranking(20), ensure_ascii=False))

    if path == '/sync' and method == 'POST':
        try:
            inc = json.loads(body)
            loc = load_ranking()
            for n, d in inc.items():
                if n not in loc or d.get('points', 0) > loc[n].get('points', 0):
                    loc[n] = d
            save_ranking(loc)
            return http_response(200, 'ok', 'text/plain')
        except Exception:
            return http_response(400, 'bad', 'text/plain')

    # Arquivo estático
    fp = '/index.html' if path == '/' else path.split('?')[0]
    file_path = CLIENT_DIR / fp.lstrip('/')
    try:
        data = file_path.read_bytes()
        ext = file_path.suffix
        ct = MIME.get(ext, 'text/plain')
        header = (
            f'HTTP/1.1 200 OK\r\n'
            f'Content-Type: {ct}\r\n'
            f'Content-Length: {len(data)}\r\n'
            f'Access-Control-Allow-Origin: *\r\n'
            f'Connection: close\r\n\r\n'
        ).encode()
        return header + data
    except Exception:
        return http_response(404, 'Not found', 'text/plain')


# ── Conexão principal (HTTP + WebSocket) ────────────────────────────────────

async def handle_connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """Gerencia uma conexão TCP: detecta se é HTTP ou WebSocket upgrade."""
    try:
        # Lê a requisição HTTP
        header_data = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout=15)
        header_text = header_data.decode('utf-8', errors='replace')
        lines = header_text.split('\r\n')
        if not lines:
            writer.close()
            return

        request_line = lines[0]
        parts = request_line.split(' ')
        method = parts[0] if len(parts) > 0 else 'GET'
        path = parts[1] if len(parts) > 1 else '/'

        # Parse headers
        headers = {}
        for line in lines[1:]:
            if ':' in line:
                k, v = line.split(':', 1)
                headers[k.strip().lower()] = v.strip()

        # Verifica se é WebSocket upgrade
        if headers.get('upgrade', '').lower() == 'websocket':
            metrics['totalConns'] += 1
            ws_key = headers.get('sec-websocket-key', '')
            accept = ws_accept_key(ws_key)
            handshake = (
                'HTTP/1.1 101 Switching Protocols\r\n'
                'Upgrade: websocket\r\n'
                'Connection: Upgrade\r\n'
                f'Sec-WebSocket-Accept: {accept}\r\n\r\n'
            ).encode()
            writer.write(handshake)
            await writer.drain()

            # Extrai token da URL para reconexão
            url_token = None
            if '?' in path:
                qs = urllib.parse.parse_qs(path.split('?', 1)[1])
                url_token = qs.get('token', [None])[0]

            await handle_websocket(reader, writer, url_token)
            return

        # Requisição HTTP normal
        body = ''
        cl = int(headers.get('content-length', 0))
        if cl > 0:
            body_data = await asyncio.wait_for(reader.read(cl), timeout=5)
            body = body_data.decode('utf-8', errors='replace')

        response = handle_http(method, path, body)
        writer.write(response)
        await writer.drain()
        writer.close()

    except (asyncio.TimeoutError, ConnectionResetError, BrokenPipeError):
        try:
            writer.close()
        except Exception:
            pass
    except Exception as e:
        try:
            writer.close()
        except Exception:
            pass


# ── WebSocket Handler ───────────────────────────────────────────────────────

async def handle_websocket(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, url_token: Optional[str]):
    """Gerencia uma conexão WebSocket."""
    meta: Optional[PlayerMeta] = None

    try:
        # Reconexão via token
        if url_token and url_token in pending_reconn:
            pending = pending_reconn.pop(url_token)
            pending['task'].cancel()
            metrics['totalReconn'] += 1
            room = rooms.get(pending['roomId'])
            if not room or room.over:
                writer.write(ws_encode_text(json.dumps({'type': 'error', 'message': 'Sala encerrada.'})))
                await writer.drain()
                writer.close()
                return

            meta = PlayerMeta(writer, pending['nick'], '')
            meta.room_id = room.id
            meta.player_idx = pending['playerIdx']
            room.players[pending['playerIdx']] = meta
            room.tokens[pending['playerIdx']] = None
            players[meta.id] = meta

            meta.send({'type': 'reconnected', 'room': room.id, 'player': pending['playerIdx'],
                       'message': f'Reconexão bem-sucedida! Você voltou para a sala {room.id}.'})

            opp_idx = 1 - pending['playerIdx']
            if opp_idx < len(room.players) and room.players[opp_idx]:
                room.players[opp_idx].send({
                    'type': 'opponent_reconnected',
                    'message': f'{pending["nick"]} voltou! O jogo continua.'
                })

            room.broadcast(room.status())
            room.broadcast({'type': 'turn', 'player': room.turn,
                            'message': f'É a vez de {room.nicks[room.turn]}.'})
        else:
            # Nova conexão
            token = secrets.token_hex(16)
            meta = PlayerMeta(writer, 'Jogador', token)
            players[meta.id] = meta

            room = join_room(meta)
            if room is None:
                pos = wait_queue.index(meta) + 1 if meta in wait_queue else 1
                meta.send({
                    'type': 'queue_position', 'position': pos,
                    'total': len(wait_queue), 'server': SERVER_ID,
                    'message': f'Posição {pos} da fila. Aguardando adversário...'
                })
            else:
                idx = meta.player_idx
                room.tokens[idx] = token
                if idx == 0:
                    msg = f'Você é o Jogador 1 na sala {room.id}. Aguardando adversário...'
                else:
                    msg = f'Você é o Jogador 2 na sala {room.id}. O jogo vai começar!'
                meta.send({
                    'type': 'welcome', 'server': SERVER_ID,
                    'room': room.id, 'player': idx, 'token': token,
                    'message': msg
                })
                if room.started:
                    room.broadcast({'type': 'start', 'message': 'Dois jogadores conectados! O jogo começou.'})
                    room.broadcast(room.status())
                    room.broadcast({'type': 'turn', 'player': room.turn,
                                    'message': f'É a vez de {room.nicks[room.turn]}.'})

        # Inicia ping
        meta.ping_task = asyncio.ensure_future(ping_loop(meta))

        # Loop de leitura
        buf = b''
        while meta.alive:
            try:
                data = await asyncio.wait_for(reader.read(4096), timeout=PING_TIMEOUT + 5)
            except asyncio.TimeoutError:
                break
            if not data:
                break

            buf += data
            frame_list, buf = ws_decode_frames(buf)

            for ftype, fdata in frame_list:
                if ftype == 'close':
                    meta.alive = False
                    break
                elif ftype == 'ping':
                    writer.write(ws_encode_pong(fdata))
                elif ftype == 'pong':
                    if meta.ping_sent_at > 0:
                        meta.latency = int(time.time() * 1000 - meta.ping_sent_at)
                        if meta.latency > HIGH_LATENCY:
                            meta.send({'type': 'latency_warning', 'latency': meta.latency,
                                        'message': f'Latência alta: {meta.latency}ms.'})
                        room = rooms.get(meta.room_id)
                        if room:
                            room.broadcast({'type': 'latency_update', 'latencies': room.latencies()})
                elif ftype == 'text':
                    try:
                        msg = json.loads(fdata)
                    except Exception:
                        continue
                    await process_message(meta, msg)

    except (ConnectionResetError, BrokenPipeError, asyncio.CancelledError):
        pass
    except Exception as e:
        log(f'Erro WS: {e}')
    finally:
        # Cleanup
        if meta:
            meta.alive = False
            if meta.ping_task:
                meta.ping_task.cancel()
            players.pop(meta.id, None)
            metrics['disconnects'] += 1

            # Remove da fila
            if meta in wait_queue:
                wait_queue.remove(meta)
                broadcast_queue()
            else:
                # Desconectou de uma sala
                room = rooms.get(meta.room_id)
                if room and not room.over:
                    if meta.player_idx < len(room.players):
                        room.players[meta.player_idx] = None
                    schedule_reconnect(room.id, meta.player_idx)

        try:
            writer.close()
        except Exception:
            pass


async def process_message(meta: PlayerMeta, msg: dict):
    """Processa uma mensagem WebSocket do cliente."""
    mtype = msg.get('type', '')

    if mtype == 'ping':
        meta.send({'type': 'pong', 'ts': msg.get('ts')})
        return

    if mtype == 'nick':
        nick = str(msg.get('nick', '')).strip()[:20] or meta.nick
        meta.nick = nick
        room = rooms.get(meta.room_id)
        if room:
            room.nicks[meta.player_idx] = nick
            room.broadcast({'type': 'nick_update', 'player': meta.player_idx,
                            'nick': nick, 'nicks': room.nicks})
        return

    if mtype == 'get_ranking':
        meta.send({'type': 'ranking', 'data': top_ranking(20)})
        return

    if mtype == 'get_metrics':
        meta.send({
            'type': 'metrics', 'server': SERVER_ID,
            'peerOnline': peer_online, 'peerStatus': peer_status,
            'uptime': int(time.time() - metrics['startedAt']),
            'activeRooms': len(rooms), 'activePlayers': len(players),
            'queue': len(wait_queue), **metrics
        })
        return

    room = rooms.get(meta.room_id)
    if not room:
        return

    if mtype == 'guess':
        letter = msg.get('letter', '')
        result = room.guess(meta.player_idx, letter)

        if 'error' in result:
            meta.send({'type': 'error', 'message': result['error']})
            return

        if result.get('part'):
            err_msg = f'Erro {room.errors}/6: {result["part"]}.'
            if result.get('event') == 'lose':
                err_msg += ' Boneco completo!'
            room.broadcast({'type': 'body_part', 'part': result['part'],
                            'errors': room.errors, 'message': err_msg})
        elif result.get('event') == 'hit':
            room.broadcast({'type': 'letter_hit', 'letter': result['letter'],
                            'message': f'Letra {result["letter"]} está na palavra!'})

        room.broadcast(room.status())

        if result.get('event') == 'win':
            winner = result['winner']
            add_rank(room.nicks[winner], True)
            add_rank(room.nicks[1 - winner], False)
            sync_ranking_fire()
            room.broadcast({
                'type': 'gameover', 'result': 'win', 'winner': winner,
                'word': room.word, 'ranking': top_ranking(10),
                'message': f'{room.nicks[winner]} completou a palavra! Era: {room.word}'
            })
        elif result.get('event') == 'lose':
            for n in room.nicks:
                add_rank(n, False)
            sync_ranking_fire()
            room.broadcast({
                'type': 'gameover', 'result': 'lose', 'word': room.word,
                'ranking': top_ranking(10),
                'message': f'Boneco enforcado! A palavra era: {room.word}'
            })
        else:
            room.broadcast({'type': 'turn', 'player': room.turn,
                            'message': f'É a vez de {room.nicks[room.turn]}.'})
        return

    if mtype == 'chat':
        text = str(msg.get('text', ''))[:200]
        room.broadcast({
            'type': 'chat', 'player': meta.player_idx,
            'nick': meta.nick, 'text': text,
            'message': f'{meta.nick}: {text}'
        })
        return


# ── Utilidades ──────────────────────────────────────────────────────────────

def log(msg: str):
    print(f'[{SERVER_ID}] {msg}')


# ── Main ────────────────────────────────────────────────────────────────────

async def main():
    server = await asyncio.start_server(handle_connection, '0.0.0.0', PORT)
    print()
    print('╔═══════════════════════════════════════════════════╗')
    print(f'║  JOGO DA FORCA — Servidor {SERVER_ID:<24}║')
    print(f'║  http://localhost:{PORT:<32}║')
    print('║  Endpoints: /health  /status  /metrics  /ranking  ║')
    print('╚═══════════════════════════════════════════════════╝')
    print()

    # Inicia gossip
    asyncio.ensure_future(gossip_loop())

    async with server:
        await server.serve_forever()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log('Servidor encerrado.')
