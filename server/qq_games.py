"""Persistent local tic-tac-toe. Only fresh explicit commands change a board."""
from contextlib import closing
from functools import lru_cache
import json
from server.qq_fun import FeatureSettings, turn_scope

COMMANDS = {'/井字棋': 'game_start', '/落子': 'game_move', '/棋局': 'game_view', '/结束棋局': 'game_end'}
LINES = ((0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6))
ORDER = (4,0,2,6,8,1,3,5,7)
GUIDE = '你执 X，角色执 O。发送 /落子 1～9；/棋局 查看；/结束棋局 结束。群内请先 @ 机器人，每位群友有独立棋局。'


def requested_game(value):
    if any(value.get(k) for k in ('file_info','reply_to','image_url','image_urls','record_file','video_url')):
        return None
    words = value.get('text', '').strip().split(maxsplit=1)
    return (COMMANDS[words[0]], words[1].strip() if len(words)>1 else '') if words and words[0] in COMMANDS else None


def outcome(board):
    for a,b,c in LINES:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    return 'draw' if all(board) else 'active'


@lru_cache(maxsize=20000)
def score(board, side):
    end = outcome(board)
    if end != 'active':
        return {'O': 1, 'X': -1, 'draw': 0}[end]
    values = []
    for i in ORDER:
        if not board[i]:
            child = list(board); child[i] = side
            values.append(score(tuple(child), 'X' if side=='O' else 'O'))
    return (max if side=='O' else min)(values)


def bot_move(board):
    return max((i for i in ORDER if not board[i]), key=lambda i: score(tuple(board[:i]+['O']+board[i+1:]), 'X'))


def board_text(board):
    cells = [cell or str(i+1) for i,cell in enumerate(board)]
    return '\n───┼───┼───\n'.join(' '+ ' │ '.join(cells[start:start+3]) for start in (0,3,6))


class QQGames(FeatureSettings):
    def __init__(self, private):
        super().__init__(private, 'games')
        with closing(private.store.connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS qq_games (
                kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,user_id TEXT,
                board TEXT NOT NULL,outcome TEXT NOT NULL,wins INTEGER NOT NULL,losses INTEGER NOT NULL,
                draws INTEGER NOT NULL,abandoned INTEGER NOT NULL,updated_at REAL NOT NULL,
                PRIMARY KEY(kind,bot_id,target_id,character_id,user_id))''')

    def view(self, scope, config):
        with closing(self.private.store.connect()) as db:
            rows = db.execute('SELECT * FROM qq_games WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? ORDER BY updated_at DESC', scope).fetchall()
        stats = {key: sum(row[key] for row in rows) for key in ('wins','losses','draws','abandoned')}
        stats['played'] = sum(stats[k] for k in ('wins','losses','draws'))
        return {**self.settings(scope), 'games':[{'id':'tic_tac_toe','name':'井字棋'}], 'stats':stats,
                'active':[{'user_id':row['user_id'],'board':json.loads(row['board']), 'updated_at':row['updated_at']} for row in rows if row['outcome']=='active'][:50]}

    def reference(self, turn):
        scope = turn_scope(turn)
        if not self.settings(scope)['enabled']:
            return '\n[Host game status] Local tic-tac-toe is disabled for this conversation and character. Do not claim you started a board.\n'
        with closing(self.private.store.connect()) as db:
            row = db.execute('SELECT * FROM qq_games WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND user_id=?', (*scope,turn['user_id'])).fetchone()
        facts = {k:row[k] for k in ('outcome','wins','losses','draws','abandoned')} if row else {'outcome':'not_started'}
        if row: facts['board'] = json.loads(row['board'])
        return '\n[Host local game facts for this sender only]\n'+json.dumps(facts,ensure_ascii=False)+'''
Local tic-tac-toe is enabled. Invite the user to send /井字棋 开始, /落子 1..9, /棋局 or /结束棋局 (native @ required in groups).
These explicit local commands own moves and scores, not your narration. Never claim to move or save a game via chat.
You may comment naturally on these actual scores; X=user, O=character. Do not invent past matches or other players' results.
'''

    def command(self, turn, name, arg, config, group=None):
        private = self.private; scope = turn_scope(turn); key = (*scope, turn['user_id'])
        owner = group or private
        identity = owner.identity(turn['bot_id'], turn.get('group_id') or turn['user_id'])
        if identity['character_id'] != turn['character_id']:
            raise ValueError('游戏角色已变化，请重新发送指令')
        role = identity.get('short_name') or identity.get('display_name') or identity['character_id']
        with closing(private.store.connect()) as db, db:
            table = 'qq_group_turns' if group else 'qq_turns'
            db.execute('BEGIN IMMEDIATE')
            current = db.execute(f'SELECT * FROM {table} WHERE id=?', (turn['id'],)).fetchone()
            if not current or current['state']!='generating' or current['turn_kind']!='command' or any(current[k]!=turn[k] for k in ('bot_id','user_id','character_id','text','message_id')):
                raise ValueError('游戏指令已经处理或来源改变')
            row = db.execute('SELECT * FROM qq_games WHERE kind=? AND bot_id=? AND target_id=? AND character_id=? AND user_id=?', key).fetchone()
            game = dict(row) if row else {'board':'["","","","","","","","",""]','outcome':'not_started','wins':0,'losses':0,'draws':0,'abandoned':0}
            board = json.loads(game['board']); changed = False
            if not self.read(db, scope)['enabled']:
                reply = '本会话的井字棋尚未开启，请在 QQ 控制台 → 制图与小游戏中开启。'
            elif name=='game_start' and arg not in ('','开始') or name in ('game_view','game_end') and arg:
                reply = '指令参数无效。'+GUIDE
            elif name=='game_start':
                if game['outcome']=='active': reply = '棋局还在，继续落子即可。'
                else:
                    board = ['']*9; game['outcome']='active'; changed=True
                    reply = f'和{role}的井字棋开始啦，你先手。'
                reply += '\n'+board_text(board)+'\n'+GUIDE
            elif name=='game_view':
                reply = ('还没有棋局，发送 /井字棋 开始。' if game['outcome']=='not_started' else
                         board_text(board)+'\n状态：'+{'active':'等待你落子','X':'你获胜','O':'角色获胜','draw':'平局','ended':'已结束'}[game['outcome']])
                reply += f"\n你的战绩：{game['wins']} 胜 / {game['losses']} 负 / {game['draws']} 平；主动结束 {game['abandoned']} 局。"
            elif game['outcome']!='active':
                reply = '当前没有进行中的棋局，发送 /井字棋 开始。'
            elif name=='game_end':
                game['outcome']='ended'; game['abandoned']+=1; changed=True
                reply = '这局已结束，不计胜负。想玩时再发送 /井字棋 开始。'
            elif name=='game_move':
                if arg not in tuple(str(i) for i in range(1,10)):
                    reply = '请输入 /落子 1～9，例如 /落子 5。'
                elif board[int(arg)-1]:
                    reply = '这个位置已经有棋子，请选择空位。\n'+board_text(board)
                else:
                    board[int(arg)-1]='X'; end=outcome(board); placed=None
                    if end=='active':
                        placed=bot_move(board); board[placed]='O'; end=outcome(board)
                    game['outcome']=end; changed=True
                    if end!='active': game[{'X':'wins','O':'losses','draw':'draws'}[end]]+=1
                    reply = (f'{role}落在 {placed+1} 号。\n' if placed is not None else '')+board_text(board)+'\n'
                    reply += {'active':'轮到你啦，发送 /落子 编号。','X':'这局你赢了！','O':f'这局{role}赢了，再来一局吗？','draw':'平局！这局打得很稳。'}[end]
            else:
                raise ValueError('没有这个游戏指令')
            if changed:
                db.execute('INSERT OR REPLACE INTO qq_games VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                           (*key,json.dumps(board),game['outcome'],game['wins'],game['losses'],game['draws'],game['abandoned'],private.clock()))
            reply = '【井字棋 · 本地对局】\n'+reply
            if db.execute(f"UPDATE {table} SET original='',reply=?,state='generated' WHERE id=? AND state='generating'", (reply,turn['id'])).rowcount!=1:
                raise ValueError('棋局回复未保存')
        return reply
