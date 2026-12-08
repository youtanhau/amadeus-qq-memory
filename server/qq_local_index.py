"""Disposable local vectors shared by scoped QQ retrieval sources."""
from collections import Counter
from contextlib import closing
import re
import sqlite3
from unicodedata import normalize


def phrase_keys(text):
    for word in re.findall(r'[^\W_]+',normalize('NFKC',text).casefold()):
        for i in range(len(word)-3):
            yield word[i:i+4]


def lexical_hits(entries,query,passages):
    """Recover literal names and phrases without a model or an index build."""
    phrases=set(phrase_keys(query))
    if not phrases:return []
    candidates=[]
    frequency=Counter()
    for entry in entries:
        source='\n'.join(passages(entry))
        shared=phrases.intersection(phrase_keys(source))
        if shared:
            candidates.append((entry,shared))
            frequency.update(shared)
    # Phrases shared by much of the history carry less weight than a specific match.
    candidates.sort(key=lambda item:(sum(1/frequency[phrase] for phrase in sorted(item[1])),
                                     item[0]['created_at']),reverse=True)
    return [{key:value for key,value in entry.items() if not key.startswith('_')}
            for entry,_ in candidates[:3]]


def cache_rows(path,scope):
    if not path.exists():return {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='vectors'").fetchone():return {}
        # The existing cache column is an opaque source key, historically named turn_id.
        return {r['turn_id']:dict(r) for r in db.execute('SELECT * FROM vectors WHERE kind=? AND bot_id=? AND target_id=? AND character_id=?',scope)}


def matching_entries(entries,cached,model_key=None):
    return [e for e in entries if e['id'] in cached and cached[e['id']]['source_hash']==e['_hash']
        and (model_key is None or cached[e['id']]['model_key']==model_key)]


def search_index(path,encoder,scope,entries,query,*,batch,threshold,distinct_key=None,omit=(),rank_bonus=None,
                 query_vectors=None,unindexed_matcher=None):
    if not entries:return {'state':'empty','entries':[],'indexed':0,'eligible':0,'partial':False}
    try:
        with encoder.lock:
            key=encoder.load();cached=cache_rows(path,scope)
            chosen=[e for e in entries if e['id'] not in cached or cached[e['id']]['source_hash']!=e['_hash'] or cached[e['id']]['model_key']!=key][:batch]
            if chosen:
                vectors=encoder.encode([e['_passage'] for e in chosen])
                path.parent.mkdir(parents=True,exist_ok=True)
                with closing(sqlite3.connect(path)) as db,db:
                    db.execute('''CREATE TABLE IF NOT EXISTS vectors (kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,
                        turn_id TEXT,source_hash TEXT,model_key TEXT,vector BLOB,PRIMARY KEY(kind,bot_id,target_id,character_id,turn_id))''')
                    for entry,vector in zip(chosen,vectors):
                        data=vector.tobytes();db.execute('INSERT OR REPLACE INTO vectors VALUES (?,?,?,?,?,?,?,?)',(*scope,entry['id'],entry['_hash'],key,data))
                        cached[entry['id']]={'source_hash':entry['_hash'],'model_key':key,'vector':data}
            ready=matching_entries(entries,cached,key)
            # Filter sources before the top-three limit, while keeping coverage over all eligible entries.
            available=[e for e in ready if e['id'] not in omit]
            hits=[]
            if query is not None and available:
                import numpy as np
                query_key=(key,query)
                vector=query_vectors.get(query_key) if query_vectors is not None else None
                if vector is None:
                    vector=encoder.encode(['query: '+query])[0]
                    if query_vectors is not None:query_vectors[query_key]=vector
                for entry in available:
                    source=np.frombuffer(cached[entry['id']]['vector'],dtype='float32')
                    if source.shape!=vector.shape:raise ValueError('索引维度无效')
                    score=float(np.dot(source,vector))
                    if score>=threshold:hits.append((score,entry))
                ranked=sorted(hits,key=lambda pair:(
                    pair[0]+(rank_bonus(pair[1]) if rank_bonus else 0),pair[1]['created_at']),reverse=True)
                hits=[];seen=set()
                for score,entry in ranked:
                    identity=entry[distinct_key] if distinct_key else entry['id']
                    if identity in seen:continue
                    seen.add(identity);hits.append((score,entry))
                    if len(hits)==3:break
            encoder.state='ready'
            result={'state':'ready' if hits or query is None else 'filtered' if ready and not available else 'empty',
                'entries':[{k:v for k,v in e.items() if not k.startswith('_')} for _,e in hits],
                'indexed':len(ready),'eligible':len(entries),'partial':len(ready)<len(entries)}
    except (OSError,ValueError,RuntimeError,sqlite3.Error,ImportError):
        encoder.state='unavailable'
        return {'state':'unavailable','entries':[],'indexed':0,'eligible':len(entries),'partial':True}
    # An index miss can leave newly delivered or revised evidence unchecked.
    if unindexed_matcher and query is not None and not result['entries'] and result['partial']:
        indexed_ids={entry['id'] for entry in ready}
        missing=[entry for entry in entries if entry['id'] not in indexed_ids and entry['id'] not in omit]
        if missing and (literal:=unindexed_matcher(missing)):
            result.update(state='ready',entries=literal,method='lexical',lexical_checked=len(missing))
    return result
