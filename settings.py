"""Настройки хостинга имеют приоритет над локальным файлом."""
from pathlib import Path
import os

def config(root=Path(__file__).resolve().parent, env=None, full=False):
    if env is None:
        env=os.environ
    local={}
    file=root/'.env'
    if file.is_file():
        for number,line in enumerate(file.read_text(encoding='utf-8-sig').splitlines(),1):
            line=line.strip()
            if not line or line.startswith('#'):
                continue
            name,sep,value=line.removeprefix('export ').partition('=')
            if not sep or not name.strip().isidentifier():
                raise SystemExit(f'Ошибка в .env, строка {number}')
            value=value.strip()
            if value.startswith(('"',"'")):
                if len(value)<2 or value[-1]!=value[0]:
                    raise SystemExit(f'Проверь кавычки в .env, строка {number}')
                value=value[1:-1]
            local[name.strip()]=value
    def read(keys,legacy=None):
        for layer in (env,local):
            found=[layer[k].strip() for k in keys if k in layer]
            if found:
                return ' '.join(found)
        if legacy and (root/legacy).is_file():
            return (root/legacy).read_text().strip()
        return ''
    token=read(['BOT_TOKEN'],'token.txt')
    if not token or any(c.isspace() for c in token):
        raise SystemExit('Укажи BOT_TOKEN в настройках хостинга или .env')
    admins=set()
    for value in read(['ADMIN_ID','ADMIN_IDS'],'admins.txt').replace(',',' ').split():
        if not value.isdecimal() or len(value)>16 or not 0<int(value)<2**53:
            raise SystemExit('Проверь ADMIN_ID или ADMIN_IDS')
        admins.add(int(value))
    path=root/(read(['DB_PATH']) or 'pluma.db')
    path.parent.mkdir(exist_ok=True,parents=True)
    if full:
        links={}
        for k in ('NEWS_URL','EVENTS_URL','CHAT_URL'):
            val=read([k])
            if val.startswith('@'):
                val='https://t.me/'+val[1:]
            if val and not val.startswith('https://t.me/'):
                raise SystemExit('Проверь '+k)
            links[k]=val
        links['EVENTS_CHAT_ID']=read(['EVENTS_CHAT_ID'])
        return token,admins,path,(read(['PAYMENT_MODE']) or 'off',read(['XROCKET_API_KEY']),
                                 read(['CASH_USER_IDS']),read(['PAY_ASSETS']) or 'USDT BTC ETH BNB SOL USDC GRAM',links)
    return token,admins,path
