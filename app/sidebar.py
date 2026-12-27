"""Mirror verified app-server projects to this desktop's local sidebar.

Never create or move a thread here. Mirror existing app-server references
and verified sender labels. Unknown layouts and conflicting links fail closed.
"""
from contextlib import closing,nullcontext
from pathlib import Path
import hashlib,json,logging,os,sqlite3,time,uuid
import settings

PROJECTS='local-projects'
MAPPING='app-server-project-id-by-legacy-project-id-by-host'
ASSIGN='thread-project-assignments'
HOSTS='thread-project-membership-host-ids'
ORDER='project-order'
SECTIONS='sidebar-custom-sections-v3'
LIST='unified-sidebar-project-order-v1'
EXPAND='sidebar-project-expanded-v1-codex:'
GLOBAL=(PROJECTS,MAPPING,ASSIGN,HOSTS,ORDER,'projectless-thread-ids')

class LayoutError(Exception):pass
class MissingLink(LayoutError):pass
def require(ok):
    if not ok:raise LayoutError('桌面项目、分区或会话归属需要核对')

def encode(data):
    return json.dumps(data,ensure_ascii=False,separators=(',',':'))

def _title_digest(project_id,uid,title):
    # Bind each retired label to a single verified project and person. Keep
    # internal whitespace significant: an owner can use it in a custom title.
    return hashlib.sha256(encode(['sidebar-title-v1',project_id,uid,title]).encode()).hexdigest()

def _managed(project,title):
    return bool(isinstance(title,str) and title.strip() and
                (title==project['name'] or title==project['previous'] or title in project['defaults']
                 or (project.get('retired') and _title_digest(project['id'],project['label_uid'],title)
                     in project['retired'])))

def sync(db,host,section_id,projects,backup,*,dry=False,links_only=False,local_section=None):
    """Write only the affected settings, in one short transaction."""
    db.execute('BEGIN' if dry else 'BEGIN IMMEDIATE')
    try:
        state={};before={}
        def read(k,scope=None,missing=False):
            rows=db.execute('SELECT scope,value FROM settings WHERE key=?',(k,)).fetchall()
            if not rows and missing:
                before[k]=(scope,None);return
            if not rows and standalone and k in (SECTIONS,MAPPING):raise MissingLink
            require(len(rows)==1 and (scope is None or rows[0][0]==scope))
            before[k]=rows[0]
            state[k]=json.loads(rows[0][1])
        standalone=local_section is not None
        for k in GLOBAL:
            # An unused desktop may not have created its lists of exclusions
            # or assignments yet. Never invent an account, host or section.
            optional=standalone and not links_only and k in (PROJECTS,ORDER,ASSIGN,HOSTS,'projectless-thread-ids')
            read(k,'global',optional)
            if k not in state:state[k]=[] if k in (ORDER,'projectless-thread-ids') else {}
        read(SECTIONS)
        scope=before[SECTIONS][0]
        require(scope!='global')
        require(isinstance(state[ORDER],list))
        require(isinstance(state['projectless-thread-ids'],list))
        require(all(isinstance(state[k],dict) for k in (PROJECTS,MAPPING,ASSIGN,HOSTS,SECTIONS)))
        links=state[MAPPING].get(host)
        if standalone and links is None:raise MissingLink
        require(isinstance(links,dict) and (links or standalone))
        matches=[(data,s) for data in state[SECTIONS].values() for s in data['sections']
            if s.get('hostSectionIds',{}).get('local')==section_id and (standalone or s['name']=='班子')]
        if standalone and not matches:raise MissingLink
        require(len(matches)==1)
        account,section=matches[0]
        if standalone:
            require(local_section in ('班子','Banzi') and section['name']==local_section)
            require(len(projects)==1)
            if links_only:
                require(projects[0].get('local_id') and not projects[0].get('flat'))
            sections=[s for data in state[SECTIONS].values() for s in data['sections']]
            require(all(isinstance(s['itemKeys'],list) for s in sections))
        require(isinstance(section['itemKeys'],list))
        ids=[]
        for project in projects:
            server=project['id'];root=Path(project['root'])
            require(root.is_absolute() and root.resolve(strict=True)==root and root.is_dir())
            require(project['name'].strip() and project['threads'])
            existing=[k for k,p in state[PROJECTS].items() if any(Path(r)==root for r in p['rootPaths'])]
            mapped=[k for k,v in links.items() if v==server]
            require(len(existing)<=1 and len(mapped)<=1 and (not mapped or existing==mapped))
            if standalone:
                # Never reclaim a moved or removed project. The recorded local
                # ID is separate from the server's project and Banzi's key.
                known=project.get('local_id')
                if known:
                    require(existing==[known] and 'codex:project:'+known in section['itemKeys'])
                if existing:
                    item='codex:project:'+existing[0]
                    require(not any(item in s['itemKeys'] for s in sections if s is not section))
                for tid in project['threads']:
                    item='codex:thread:local:'+tid
                    require(not any(item in s['itemKeys'] for s in sections if s is not section))
                    if item in section['itemKeys']:
                        require(project.get('flat') and section['itemKeys'].count(item)==1)
                        section['itemKeys'].remove(item)
            if links_only:
                # A background repair cannot create a project, override a move
                # or change the user's section, sort order or expansion state.
                require(existing and existing==mapped and 'previous' not in project)
                require('codex:project:'+existing[0] in section['itemKeys'])
                for tid in project['threads']:
                    require(not any(_in_section(a,tid) for a in state[SECTIONS].values()))
            if 'previous' in project:
                # A name refresh must never create a second project, assign
                # threads, or change order, expansion or section membership.
                if not existing:raise MissingLink
                pid=existing[0];p=state[PROJECTS][pid]
                require(p['id']==pid and len(p['rootPaths'])==1 and pid not in ids)
                require(links.get(pid,server)==server and _managed(project,p['name']))
                item='codex:project:'+pid
                require(not any(item in s['itemKeys'] for s in account['sections'] if s is not section))
                missing=not mapped or item not in section['itemKeys']
                for tid in project['threads']:
                    target=dict(projectKind='local',projectId=pid)
                    require(state[ASSIGN].get(tid,target)==target and state[HOSTS].get(tid,'local')=='local'
                            and tid not in state['projectless-thread-ids'])
                    missing=missing or tid not in state[ASSIGN] or tid not in state[HOSTS]
                if missing:raise MissingLink
                if p['name']!=project['name']:
                    p.update(name=project['name'],updatedAt=int(time.time()*1000))
                ids.append(pid)
                continue
            if existing:
                pid=existing[0];p=state[PROJECTS][pid]
                if standalone and not links_only and known and p['name']!=project['name']:
                    require(_title_digest(server,project['uid'],p['name'])==project.get('label_digest'))
                    p.update(name=project['name'],updatedAt=int(time.time()*1000))
                require(p['id']==pid and len(p['rootPaths'])==1 and p['name']==project['name'])
                require(links.get(pid,server)==server)
            else:
                pid=str(uuid.uuid4());now=int(time.time()*1000)
                state[PROJECTS][pid]=dict(id=pid,name=project['name'],rootPaths=[str(root)],createdAt=now,updatedAt=now)
            require(pid not in ids)
            ids.append(pid);links[pid]=server
            item='codex:project:'+pid
            require(not any(item in s['itemKeys'] for s in account['sections'] if s is not section))
            if not links_only and pid not in state[ORDER]:state[ORDER].append(pid)
            # Keep the desktop's own ordering intact. A project in a custom
            # section needs no additional entry in the general sidebar list.
            if item not in section['itemKeys']:section['itemKeys'].insert(0,item)
            for tid in project['threads']:
                target=dict(projectKind='local',projectId=pid)
                require(tid not in state['projectless-thread-ids'])
                require(state[ASSIGN].get(tid,target)==target and state[HOSTS].get(tid,'local')=='local')
                state[ASSIGN][tid]=target;state[HOSTS][tid]='local'
            if links_only:continue
            read(EXPAND+pid,scope,True)
            if EXPAND+pid not in state:state[EXPAND+pid]=True
        if standalone and before['projectless-thread-ids'][1] is None:
            state.pop('projectless-thread-ids')
        changes={k:encode(v) for k,v in state.items() if before[k][1] is None or json.loads(before[k][1])!=v}
        if changes and not dry:
            backup({k:[*before[k],hashlib.sha256(v.encode()).hexdigest()] for k,v in changes.items()})
            for k,value in changes.items():
                s,old=before[k]
                if old is None:
                    db.execute('INSERT INTO settings(scope,key,value) VALUES (?,?,?)',(s,k,value))
                else:
                    require(db.execute('UPDATE settings SET value=? WHERE scope=? AND key=? AND value=?',
                                       (value,s,k,old)).rowcount==1)
        db.commit()
        return dict(ids=ids,changes=len(changes),chats=sum(len(p['threads'])for p in projects))
    except BaseException:
        db.rollback()
        raise

def restore(db,backup):
    """Restore an exact, unchanged set of settings or leave all of them alone."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        for k,(scope,old,digest) in backup.items():
            require(k in (*GLOBAL,SECTIONS,LIST) or k.startswith(EXPAND))
            row=db.execute('SELECT value FROM settings WHERE scope=? AND key=?',(scope,k)).fetchone()
            require(row and hashlib.sha256(row[0].encode()).hexdigest()==digest)
            if old is None:
                db.execute('DELETE FROM settings WHERE scope=? AND key=?',(scope,k))
            else:
                db.execute('UPDATE settings SET value=? WHERE scope=? AND key=?',(old,scope,k))

def local_database(team):
    """Use only the local login selected by this standalone installation."""
    import provider_config
    require(not settings.desktop() and not getattr(team,'mockapi',None)
            and not getattr(team,'demo',False))
    home=provider_config.local_home(team.root/'.codex-community')
    require(home and home.is_absolute() and home.resolve(strict=True)==home)
    path=home/'.codex-global-state.sqlite'
    require(path.resolve(strict=True)==path and path.is_file() and path.stat().st_nlink==1)
    return path

def mirror_local(team,section,project,*,dry=False,links_only=False):
    """Persist one verified project. The desktop owns every unrelated key."""
    path=local_database(team)
    host='local:'+str(path.parent)
    def save(data):
        codec=team.s.codec
        buf=encode(dict(host=host,settings=data)).encode()
        dest=team.s.root/('local-sidebar-'+uuid.uuid4().hex+'.bak')
        with dest.open('xb') as f:
            f.write(codec.protect(buf))
            f.flush()
            os.fsync(f.fileno())
        require(codec.unprotect(dest.read_bytes())==buf)
    mode='ro' if dry else 'rw'
    with closing(sqlite3.connect(path.as_uri()+'?mode='+mode,uri=True,timeout=0.25)) as db:
        return sync(db,host,section['id'],[project],save,
                    dry=dry,local_section=section['name'],links_only=links_only)

def restore_local(team,backup):
    """Undo the local settings transaction only when its exact images survive."""
    path=local_database(team)
    backup=Path(backup)
    require(backup.parent==team.s.root and backup.name.startswith('local-sidebar-')
            and backup.suffix=='.bak' and backup.resolve(strict=True)==backup)
    data=json.loads(team.s.codec.unprotect(backup.read_bytes()))
    require(data['host']=='local:'+str(path.parent))
    with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=0.25)) as db:
        restore(db,data['settings'])

def sync_label(team,project,uid,guard,write,*,dry=False):
    """Keep deliberate custom project titles. Retry a partial rename safely."""
    from team import group_record,sender_name,teammate_label,teammate_name
    marker='sidebar:label:'+project['id']
    previous=team.s.get(marker,{})
    require(not previous or previous['uid']==uid)
    t=team.get()
    require(guard(t))
    alias=t.get('viewNames',{}).get(uid,'')
    nickname=sender_name(t['people'][uid].get('name'))
    group=group_record(t,uid)
    name=(teammate_name(t,uid,project=True) if group
          else alias.strip() or nickname or teammate_label(t,uid,project=True))
    def unchanged():
        latest=team.get()
        return (guard(latest) and latest.get('viewNames',{}).get(uid,'')==alias
                and sender_name(latest['people'][uid].get('name'))==nickname
                and (not group or teammate_name(latest,uid,project=True)==name))
    old=project['name']
    number=f"{list(t['people']).index(uid)+1:02d}"
    placeholders=('同事','班友 '+number,'Teammate '+number)
    # Legacy markers predate aliases. Only a directory name can survive a clear.
    known=sender_name(previous.get('nickname'))
    if not known and not previous.get('alias'):
        known=sender_name(previous.get('name'))
    if known in placeholders:known=''
    defaults=placeholders+tuple(x for x in (nickname,known) if x)
    if group:
        # A group is never named after its sender. Only a title actually
        # assigned to this project is eligible for a later automatic rename.
        placeholders=defaults=()
        known=''
    elif not alias.strip() and not nickname:
        name=known or name
    retired=previous.get('retired',[])
    require(isinstance(retired,list) and all(isinstance(x,str) and len(x)==64 for x in retired))
    target=dict(project,name=name,previous=previous.get('name'),defaults=defaults,
                retired=retired,label_uid=uid)
    if not _managed(target,old):return
    preview=write(target,True)
    if dry:
        if isinstance(preview,dict) and old!=name:
            return dict(preview,changes=max(1,preview['changes']))
        return preview
    def current():
        record=team.api.call('project/read',projectId=project['id'])['project']
        require(record['id']==project['id'] and len(record['roots'])==1
                and Path(record['roots'][0]['path'])==project['root'])
        return record['name']
    # Store only the latest display name and the nickname needed when an alias
    # is cleared. Retired names are compared by scoped digest, never by prefix.
    past=[_title_digest(project['id'],uid,x) for x in (previous.get('name'),known)
          if x and x!=name and x!=nickname and x not in placeholders]
    history=list(dict.fromkeys(past+retired))[:12]
    updated=dict(uid=uid,name=name,alias=bool(alias.strip()),nickname=nickname or known,retired=history)
    if old==name and not preview['changes'] and previous==updated:return preview
    require(current()==old and unchanged())
    if old!=name:
        team.api.call('project/update',projectId=project['id'],name=name)
        require(current()==name)
    require(unchanged())
    # Revalidate the local setting after the RPC even if it matched at preview.
    result=write(target,False)
    with getattr(team,'lock',nullcontext()):
        require(unchanged() and team.s.get(marker,{})==previous)
        if previous!=updated:team.s.put(marker,updated)
    return result

def repair_saved_labels(team,channels):
    """Return one channel per project requiring ordinary link sync before repair."""
    from team import recipient_id
    t=team.get()
    seen=set();pending={}
    for cid in channels:
        c=t['chats'].get(cid)
        if not c or c.get('uid')=='owner' or not c.get('verifiedProfile'):
            continue
        uid,mid,project=c['uid'],c['member'],c['project']
        person=t.get('people',{}).get(uid,{})
        version=t.get('apps',{}).get(mid,{}).get('version')
        if not version or not recipient_id(t,c) or project in seen:
            continue
        def bound(current):
            return (cid not in current['revoked'] and uid not in current['owners']
                and current.get('viewNames',{}).get(uid)==t.get('viewNames',{}).get(uid)
                and current['chats'].get(cid)==c and current['people'].get(uid)==person
                and not current['members'][mid].get('retired')
                and current['apps'].get(mid,{}).get('version')==version)
        if not bound(t):continue
        try:
            verified(team,[cid],name_guard=bound)
        except MissingLink:
            pending.setdefault(project,cid)
            continue
        except LayoutError:
            # New links are installed by the ordinary sync below. Custom or
            # conflicting projects must not block other teammates' label repairs.
            continue
        seen.add(project)
    return [cid for project,cid in pending.items() if project not in seen]

def _in_section(account,tid):
    return any('codex:thread:local:'+tid in s['itemKeys'] for s in account['sections'])

def _desktop_db():
    home=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')).resolve()
    path=home/'.codex-global-state.sqlite'
    require(path.resolve()==path and path.is_file())
    return path

def _repair_binding(team,t,chat):
    """Check the live head again at commit time. Never use a message as a thread ID."""
    import dialogs
    from team import recipient_id
    cid=chat['cid']
    base=t['chats'].get(cid)
    require(base and cid not in t['revoked'])
    member=team.member(t,base['member'])
    team.check_path(base)
    if chat==base:
        require(base['uid']=='owner')
        return member['name']
    require(chat.get('continuedFrom') and member.get('ready'))
    if base['uid']!='owner':
        require(base.get('verifiedProfile') and base['uid'] not in t.get('owners',{})
                and recipient_id(t,base))
    logical=dialogs.select(team,base,chat.get('dialog',''))
    require(dialogs.execution(team,logical)==chat)
    return dialogs.codex_name(team,member,chat)

def verified(team,channels,*,dry=False,name_guard=None,repair=None,stop=None):
    require(settings.desktop())
    from protect import _WindowsUserCodec
    from team import group_record
    t=team.get();api=team.api
    if name_guard:require(len(channels)==1 and name_guard(t))
    if repair is not None:
        require(not name_guard and channels==[repair['cid']])
        expected=_repair_binding(team,t,repair)
        # Metadata reads must not queue behind the writer for a busy conversation.
        api=api.reader
    def running():
        require(stop is None or not stop.is_set())
    running()
    sections=[s['id']for s in api.rows('threadSection/list') if s['name']=='班子']
    require(len(sections)==1)
    running()
    available={x['id']:x for x in api.rows('project/list')}
    targets={}
    for cid in channels:
        c=repair if repair is not None else t['chats'][cid]
        m=team.member(t,c['member'])
        uid=c['uid'];owner=uid=='owner'
        if c.get('group') or t.get('people',{}).get(uid,{}).get('group'):
            require(not owner and c.get('group') is True and group_record(t,uid))
        if name_guard:require(not owner and uid not in t['owners'])
        require(cid==uid+':'+m['id'] and cid not in t['revoked'] and (owner or c.get('verifiedProfile')))
        root=team.root/'项目'/('班长' if owner else uid)
        require(root.resolve()==root and root.parent==team.root/'项目' and Path(c['cwd'])==root/m['id'])
        running()
        check=api.read(c,False)
        running()
        require(check.get('name')==(expected if repair is not None else m['name'])
                and check.get('projectId')==c['project'] and check['id']==c['thread'])
        if repair is not None:
            require(not check.get('ephemeral') and not check.get('archived') and not check.get('section')
                    and 'archived_sessions' not in Path(check.get('path') or '').parts)
        p=available[c['project']]
        require(len(p['roots'])==1 and Path(p['roots'][0]['path'])==root)
        if owner:require(p['name']=='班长')
        group=targets.setdefault(p['id'],dict(id=p['id'],root=root,name=p['name'],threads=[]))
        require(c['thread'] not in group['threads'])
        group['threads'].append(c['thread'])
    require(targets)
    path=_desktop_db()
    home=path.parent
    def save(data):
        codec=_WindowsUserCodec()
        buf=encode(data).encode()
        dest=team.s.root/('sidebar-'+uuid.uuid4().hex+'.bak')
        with dest.open('xb') as f:f.write(codec.protect(buf))
        require(codec.unprotect(dest.read_bytes())==buf)
    timeout=0 if repair is not None else 2
    with closing(sqlite3.connect(path.as_uri()+('?mode=ro' if dry else '?mode=rw'),uri=True,timeout=timeout)) as db:
        if name_guard:
            def write(project,preview):
                return sync(db,'local:'+str(home),sections[0],[project],save,dry=preview)
            return sync_label(team,group,uid,name_guard,write,dry=dry)
        if repair is not None:
            # Do not hold the team lock across any Codex RPC.
            with team.lock:
                running()
                now=team.get()
                require(now['chats'].get(cid)==t['chats'][cid]
                        and _repair_binding(team,now,repair)==expected)
                return sync(db,'local:'+str(home),sections[0],[group],save,dry=dry,links_only=True)
        return sync(db,'local:'+str(home),sections[0],list(targets.values()),save,dry=dry)

def reconcile_owner(team,stop=None,*,dry=False):
    """Repair owner links and current continuations in existing verified projects."""
    import dialogs
    if not settings.desktop() or team.mockapi:return 0,0
    path=_desktop_db()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        rows=db.execute("SELECT scope,key,value FROM settings WHERE key IN (?,?,?,?)",
                        (ASSIGN,HOSTS,'projectless-thread-ids',SECTIONS)).fetchall()
    require(len(rows)==4 and all((scope=='global')==(key!=SECTIONS) for scope,key,_ in rows))
    state={key:json.loads(value) for _,key,value in rows}
    require(isinstance(state['projectless-thread-ids'],list))
    require(all(isinstance(state[k],dict) for k in (ASSIGN,HOSTS,SECTIONS)))
    t=team.get()
    count=skipped=0
    for cid,base in t['chats'].items():
        if stop is not None and stop.is_set():break
        if (not base.get('thread') or not base.get('project') or cid!=base.get('cid')
                or cid in t['revoked'] or t['members'].get(base['member'],{}).get('retired')):
            continue
        try:
            chats=dialogs.sidebar_chats(team,base)
        except Exception:
            skipped+=1
            continue
        for c in chats:
            if stop is not None and stop.is_set():break
            tid=c['thread']
            if (not (c==base and c['uid']=='owner' or c.get('continuedFrom'))
                    or tid in state['projectless-thread-ids']
                    or state[HOSTS].get(tid,'local')!='local'
                    or (tid in state[ASSIGN] and tid in state[HOSTS])
                    or any(_in_section(a,tid) for a in state[SECTIONS].values())):
                continue
            try:
                result=verified(team,[cid],repair=c,stop=stop,dry=dry)
            except LayoutError:
                skipped+=1
                continue
            except Exception:
                skipped+=1
                logging.getLogger(__name__).warning('Unable to verify a sidebar link. Will retry.')
                continue
            count+=bool(result['changes'])
    return count,skipped

def watch_owner(team,stop):
    """Run on desktop startup and periodically, independent of message delivery."""
    if not settings.desktop() or team.mockapi:return
    delay=30
    while not stop.is_set():
        try:
            repaired,skipped=reconcile_owner(team,stop)
            retry=skipped and not repaired
        except Exception:
            logging.getLogger(__name__).warning('Sidebar unavailable. Will retry.')
            retry=True
        if stop.wait(delay):break
        delay=min(delay*2,300) if retry else 30
