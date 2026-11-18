"""Persistent draft work, fair user/campaign turns and sampled send pacing."""
from datetime import datetime, timedelta, timezone
import os, uuid


def ensure_preparation_schema(store):
    conn = store._conn()
    try:
        if 'draft_revision' not in {r[1] for r in conn.execute('PRAGMA table_info(campaigns)')}:
            conn.execute('ALTER TABLE campaigns ADD COLUMN draft_revision INTEGER NOT NULL DEFAULT 0')
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS campaign_preparation(
                send_id INTEGER PRIMARY KEY,state TEXT NOT NULL,revision TEXT NOT NULL,
                account_id INTEGER NOT NULL DEFAULT 0,lease TEXT NOT NULL DEFAULT '',
                lease_until TEXT NOT NULL DEFAULT '',retry_after TEXT NOT NULL DEFAULT '',
                attempts INTEGER NOT NULL DEFAULT 0,error TEXT NOT NULL DEFAULT '',
                pid INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS preparation_turns(
                scope TEXT NOT NULL,identity TEXT NOT NULL,sequence INTEGER NOT NULL,
                PRIMARY KEY(scope,identity));
            CREATE TABLE IF NOT EXISTS campaign_pacing(
                scope TEXT NOT NULL,identity INTEGER NOT NULL,anchor TEXT NOT NULL,
                next_at TEXT NOT NULL,PRIMARY KEY(scope,identity));
        ''')
        conn.commit()
    finally:
        conn.close()


class PreparationStoreMixin:
    def preparation_candidates(self, now_iso, *, limit=100):
        conn = self._conn()
        try:
            for send_id,pid in conn.execute("SELECT send_id,pid FROM campaign_preparation WHERE state='working'").fetchall():
                try:
                    if pid:
                        os.kill(pid,0)
                except ProcessLookupError:
                    conn.execute("UPDATE campaign_preparation SET lease_until='' WHERE send_id=? AND pid=?",(send_id,pid))
                except PermissionError:
                    pass
            conn.commit()
            rows = conn.execute('''
                SELECT s.id,s.campaign_id,c.user_id,s.email,s.step,s.attempts,
                       s.not_before,CAST(c.draft_revision AS TEXT)
                FROM campaign_sends s JOIN campaigns c ON c.id=s.campaign_id
                LEFT JOIN campaign_preparation p ON p.send_id=s.id
                LEFT JOIN preparation_turns u ON u.scope='user' AND u.identity=c.user_id
                LEFT JOIN preparation_turns t ON t.scope='campaign' AND t.identity=CAST(c.id AS TEXT)
                WHERE s.state='pending' AND c.status IN ('scheduled','running')
                AND (p.send_id IS NULL OR p.revision<>CAST(c.draft_revision AS TEXT)
                  OR (p.state='working' AND p.lease_until<=?)
                  OR (p.state='waiting' AND p.retry_after<=?)
                  OR (p.state='ready' AND NOT EXISTS(SELECT 1 FROM campaign_drafts d
                       WHERE d.campaign_id=c.id AND d.email=s.email AND d.step=s.step)))
                ORDER BY COALESCE(u.sequence,0),COALESCE(t.sequence,0),
                    CASE WHEN s.not_before='' THEN c.start_at ELSE s.not_before END,s.id LIMIT ?
            ''', (now_iso, now_iso, limit)).fetchall()
            return [dict(zip(['id','campaign_id','user_id','email','step','attempts','not_before','revision'], r)) for r in rows]
        finally:
            conn.close()

    def claim_preparation(self, candidate, now_iso, *, lease_seconds=1200):
        conn = self._conn()
        try:
            conn.execute('BEGIN IMMEDIATE')
            live = conn.execute("SELECT CAST(c.draft_revision AS TEXT),c.status,s.state FROM campaign_sends s JOIN campaigns c ON c.id=s.campaign_id WHERE s.id=?", (candidate['id'],)).fetchone()
            if not live or live[0]!=candidate['revision'] or live[1] not in ('scheduled','running') or live[2]!='pending':
                return None
            old = conn.execute('SELECT state,lease_until,revision,attempts FROM campaign_preparation WHERE send_id=?', (candidate['id'],)).fetchone()
            if old and old[0]=='working' and old[1]>now_iso:
                return None
            token = uuid.uuid4().hex
            until=(datetime.fromisoformat(now_iso)+timedelta(seconds=lease_seconds)).isoformat()
            attempts=old[3] if old and old[2]==candidate['revision'] else 0
            conn.execute('INSERT INTO campaign_preparation(send_id,state,revision,lease,lease_until,attempts,pid) VALUES(?,?,?,?,?,?,?) ON CONFLICT(send_id) DO UPDATE SET state=excluded.state,revision=excluded.revision,lease=excluded.lease,lease_until=excluded.lease_until,attempts=excluded.attempts,pid=excluded.pid',
                (candidate['id'],'working',candidate['revision'],token,until,attempts,os.getpid()))
            sequence=conn.execute('SELECT COALESCE(MAX(sequence),0)+1 FROM preparation_turns').fetchone()[0]
            for scope, identity in [('user',candidate['user_id']),('campaign',str(candidate['campaign_id']))]:
                conn.execute('INSERT INTO preparation_turns VALUES(?,?,?) ON CONFLICT(scope,identity) DO UPDATE SET sequence=excluded.sequence',(scope,identity,sequence))
            conn.commit()
            return token
        finally:
            conn.close()

    def finish_preparation(self, candidate, token, account_id, *, error='', now_iso='',
                           retry_seconds=None):
        conn=self._conn()
        try:
            conn.execute('BEGIN IMMEDIATE')
            live=conn.execute("SELECT CAST(c.draft_revision AS TEXT),c.status,s.state FROM campaign_sends s JOIN campaigns c ON c.id=s.campaign_id WHERE s.id=?",(candidate['id'],)).fetchone()
            job=conn.execute('SELECT lease,attempts FROM campaign_preparation WHERE send_id=?',(candidate['id'],)).fetchone()
            if not job or job[0]!=token:
                return False
            if not live or live[0]!=candidate['revision'] or live[1] not in ('scheduled','running') or live[2]!='pending':
                conn.execute('DELETE FROM campaign_preparation WHERE send_id=? AND lease=?',(candidate['id'],token))
                conn.commit();return False
            attempts=job[1]+(1 if error else 0)
            delay = min(900, 30 * 2**min(attempts, 5))
            if retry_seconds is not None:
                delay = min(3600, max(60, int(retry_seconds)))
            retry=(datetime.fromisoformat(now_iso)+timedelta(seconds=delay)).isoformat() if error else ''
            conn.execute("UPDATE campaign_preparation SET state=?,account_id=?,lease='',lease_until='',pid=0,retry_after=?,attempts=?,error=? WHERE send_id=? AND lease=?",
                ('waiting' if error else 'ready',account_id,retry,attempts,error[:250],candidate['id'],token))
            conn.commit();return True
        finally:
            conn.close()

    def prepared_account(self, send_id, revision):
        conn=self._conn()
        try:
            row=conn.execute("SELECT account_id FROM campaign_preparation WHERE send_id=? AND state='ready' AND revision=?",(send_id,revision)).fetchone()
            return int(row[0]) if row else None
        finally:
            conn.close()

    def draft_revision(self, campaign_id):
        conn=self._conn()
        try:
            row=conn.execute('SELECT CAST(draft_revision AS TEXT) FROM campaigns WHERE id=?',(campaign_id,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def prepared_pending_count(self, account_id):
        conn=self._conn()
        try:
            return conn.execute("SELECT COUNT(*) FROM campaign_preparation p JOIN campaign_sends s ON s.id=p.send_id WHERE p.state='ready' AND p.account_id=? AND s.state='pending'",(account_id,)).fetchone()[0]
        finally:
            conn.close()

    def invalidate_preparation(self, send_id):
        conn=self._conn()
        try:
            conn.execute("DELETE FROM campaign_preparation WHERE send_id=? AND state<>'working'",(send_id,))
            conn.commit()
        finally:
            conn.close()

    def paced_until(self, campaign_id, account_id, last_campaign, last_account, gap):
        """Sample once per completed send, including across worker restarts."""
        conn=self._conn();values=[]
        try:
            conn.execute('BEGIN IMMEDIATE')
            for scope, identity, anchor in [('campaign',campaign_id,last_campaign),('account',account_id,last_account)]:
                if not anchor:
                    continue
                stamp=anchor.isoformat()
                row=conn.execute('SELECT anchor,next_at FROM campaign_pacing WHERE scope=? AND identity=?',(scope,identity)).fetchone()
                if not row or row[0]!=stamp:
                    next_at=(anchor+timedelta(seconds=gap)).isoformat()
                    conn.execute('INSERT INTO campaign_pacing VALUES(?,?,?,?) ON CONFLICT(scope,identity) DO UPDATE SET anchor=excluded.anchor,next_at=excluded.next_at',(scope,identity,stamp,next_at))
                else:
                    next_at=row[1]
                values.append(datetime.fromisoformat(next_at))
            conn.commit()
            return max(values) if values else None
        finally:
            conn.close()

    def pending_send_state(self, send_id):
        conn=self._conn()
        try:
            row=conn.execute('SELECT state FROM campaign_sends WHERE id=?',(send_id,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def prepared_drafts(self, campaign_id, user_id, *, limit=200, offset=0):
        conn=self._conn()
        try:
            if not conn.execute('SELECT 1 FROM campaigns WHERE id=? AND user_id=?',(campaign_id,user_id)).fetchone():
                return None
            rows=conn.execute('''SELECT s.id,s.email,s.step,s.state,s.not_before,d.subject,d.body,
                CASE WHEN p.revision=CAST(c.draft_revision AS TEXT) THEN p.state ELSE 'queued' END,
                p.account_id,p.error FROM campaign_sends s JOIN campaigns c ON c.id=s.campaign_id
                LEFT JOIN campaign_drafts d ON d.campaign_id=c.id AND d.email=s.email AND d.step=s.step
                LEFT JOIN campaign_preparation p ON p.send_id=s.id
                WHERE c.id=? ORDER BY s.id LIMIT ? OFFSET ?''',(campaign_id,limit,offset)).fetchall()
            return [dict(zip(['send_id','email','step','send_state','not_before','subject','body',
                'draft_state','draft_account_id','draft_error'],r)) for r in rows]
        finally:
            conn.close()
