"""Loopback-only, token-scoped clickable onboarding and questionnaire UI."""
import argparse
import copy
import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
from store import Store, LabError, dumps, require, digest
import questionnaires
import runtime
import creative
import experiment_ui
import review_queue

PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>审美助手 · 交互工作台</title>
<style>body{font:16px/1.65 system-ui;background:#f6f2ec;color:#25282c;max-width:1100px;margin:auto;padding:24px}article,section{background:white;padding:24px;border-radius:16px;margin:18px 0}img{max-width:100%;height:300px;object-fit:contain}label{display:block;margin:10px 0}button,select,textarea{font:inherit;padding:10px;border-radius:8px}button{cursor:pointer;margin:6px;background:#244f56;color:white;border:0}textarea{width:90%;min-height:60px}#notice{position:sticky;top:0;background:#fff1bd;padding:12px}small{color:#666}</style>
<h1>准备好开始我们的创作之旅了</h1><p>先选择交流方式，随时可以调整。图片特点是观察候选，只有你的选择与补充才代表偏好。</p><div id="notice" role="status">正在读取已保存进度…</div><section id="welcome"></section><main id="cards"></main><section id="review"></section><section id="submission" hidden><button id="submit-all">总提交问卷</button><p id="submission-message" role="status" aria-live="polite"></p></section>
<script>
const token=new URLSearchParams(location.search).get('token');let state;let showAll=false;
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(path,data){let r=await fetch(path+'?token='+encodeURIComponent(token)+(showAll?'&all=1':''),{method:data?'POST':'GET',headers:{'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});let v=await r.json();if(!r.ok)throw Error(v.error);return v}
async function act(path,data){try{await api(path,data);await load();document.querySelector('#notice').textContent=state.review?state.review.message:'已保存，已自动接续下一张；未准备好的题卡将在就绪后自动出现。'}catch(e){document.querySelector('#notice').textContent=e.message+'；提交未确认，请重新读取已保存进度；当前输入仍保留。'}}
async function load(){const drafts={};document.querySelectorAll('article[data-id]').forEach(a=>drafts[a.dataset.id]={selected:[...a.querySelectorAll('input[type=checkbox]:checked')].map(x=>x.value),overall:a.querySelector('.overall').value,free:a.querySelector('.free').value,dislikes:a.querySelector('.dislikes').value});state=await api('/api/state');renderReview();renderSubmission();let s=state.settings;document.querySelector('#welcome').innerHTML='<h2>交流深度</h2><p>当前：'+esc(s.interaction.mode)+' · '+(s.onboarding.completed?'已设置':'尚未设置')+'</p>'+[['light','轻量：少提问，先创作'],['standard','标准：必要澄清与逐图选择'],['deep','深入：细看特点和适用边界']].map(([id,t])=>'<button data-mode="'+id+'">'+t+'</button>').join('');document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=()=>act('/api/onboard',{mode:b.dataset.mode,revision:s.revision}));
let q=state.questionnaire, root=document.querySelector('#cards');if(!q){root.innerHTML='<section>尚无逐图问卷。将图片放入 samples/inbox 后告诉助手“我新增了图片”，助手查看图片并生成真实特点选项，再打开本工作台。</section>';return}
root.innerHTML=(q.unprepared_sample_ids.length?'<p>整批尚有 '+q.unprepared_sample_ids.length+' 张正在准备题卡；本页会自动接续，无需重新打开链接。</p>':'')+'<h2>问卷 '+esc(q.id)+' · '+esc(q.status)+'</h2><p>共 '+q.total+' 张，题卡已准备 '+q.prepared+' 张，已回答 '+q.counts.answered+'，跳过 '+q.counts.skipped+'</p><button id="toggle">'+(showAll?'恢复分页':'全部展开 / 查看已答')+'</button>'+(q.status==='in_progress'?'<button data-control="pause">暂停</button><button data-control="end">结束本轮</button>':'<button data-control="resume">继续 / 修正</button>')+q.cards.map(c=>'<article data-id="'+esc(c.id)+'"><h3>'+esc(c.short_label)+'</h3><a target="_blank" rel="noopener" href="/image?token='+encodeURIComponent(token)+'&sample='+encodeURIComponent(c.sample_id)+'"><img src="/image?token='+encodeURIComponent(token)+'&sample='+encodeURIComponent(c.sample_id)+'"><br>打开原图</a><p>'+esc(c.overview)+'</p><small>可多选；未选保持未知。解释候选可不同意。</small>'+c.options.map(o=>'<label><input type="checkbox" value="'+esc(o.id)+'"> '+esc(o.text)+(o.type==='interpretation'?'（解释候选）':'')+'</label>').join('')+'<label>整体感受 <select class="overall"><option value="">未指定</option><option value="like">喜欢</option><option value="dislike">不太喜欢</option><option value="mixed">部分喜欢</option><option value="unsure">说不清 / 不确定</option><option value="experiment">仅作实验</option></select></label><label>补充喜欢的点 / 你自己的说法<textarea class="free"></textarea></label><label>不喜欢或希望改变的部分<textarea class="dislikes"></textarea></label><button data-save="answer">保存本图</button><button data-save="clarify">需要进一步提炼</button><button data-save="skip">跳过本图</button></article>').join('');
document.querySelector('#toggle').onclick=()=>{showAll=!showAll;load()};document.querySelectorAll('[data-control]').forEach(b=>b.onclick=()=>act('/api/control',{action:b.dataset.control,revision:q.revision}));
document.querySelectorAll('[data-save]').forEach(b=>b.onclick=()=>{let a=b.closest('article'),c=q.cards.find(c=>c.id===a.dataset.id),action=b.dataset.save;let row={question_id:c.id,question_version:c.version,action,selected_options:action==='skip'?[]:[...a.querySelectorAll('input[type=checkbox]:checked')].map(x=>x.value),overall:action==='skip'?null:a.querySelector('.overall').value||null,free_text:a.querySelector('.free').value,dislikes:action==='skip'?'':a.querySelector('.dislikes').value};row.raw_text=JSON.stringify({操作:action,选择:row.selected_options.map(id=>c.options.find(o=>o.id===id).text),整体:row.overall,补充:row.free_text,不喜欢:row.dislikes});if(c.answer_event_ids.length)row.supersedes_event=c.answer_event_ids.at(-1);act('/api/answer',{revision:q.revision,answers:[row]})});document.querySelectorAll('[data-save]').forEach(b=>b.disabled=q.status!=='in_progress');document.querySelectorAll('article[data-id]').forEach(a=>{const c=q.cards.find(c=>c.id===a.dataset.id),v=c.saved_answer;let d=drafts[a.dataset.id]||(v?{selected:v.selected_options.map(o=>o.id),overall:v.overall||'',free:v.free_text||'',dislikes:v.dislikes||''}:null);if(!d)return;a.querySelectorAll('input').forEach(i=>i.checked=d.selected.includes(i.value));a.querySelector('.overall').value=d.overall;a.querySelector('.free').value=d.free;a.querySelector('.dislikes').value=d.dislikes});document.querySelector('#notice').textContent=q.status==='completed'?'您已经完成问卷，可关闭侧边聊天。答案已保存并预固定；候选偏好仍需单独确认。':'已读取磁盘中的最新进度';}
function renderSubmission(){
 const q=state.questionnaire,section=document.querySelector('#submission');section.hidden=!q;if(!q)return;
 document.querySelector('#submission-message').textContent=q.status==='completed'?'您已经完成问卷，可关闭侧边聊天。答案已保存并预固定；候选偏好仍需单独确认。':'总提交会保存当前已填写内容；整批题目全部回答或明确跳过后，才显示完成。';
 document.querySelector('#submit-all').onclick=async()=>{
  const button=document.querySelector('#submit-all');button.disabled=true;
  const answers=[];document.querySelectorAll('article[data-id]').forEach(a=>{
   const c=q.cards.find(c=>c.id===a.dataset.id),v=c.saved_answer;
   const selected=[...a.querySelectorAll('input[type=checkbox]:checked')].map(x=>x.value),overall=a.querySelector('.overall').value||null,free=a.querySelector('.free').value,dislikes=a.querySelector('.dislikes').value;
   const values={selected:[...selected].sort(),overall,free,dislikes};
   const old=v?{selected:v.selected_options.map(o=>o.id).sort(),overall:v.overall||null,free:v.free_text||'',dislikes:v.dislikes||''}:null;
   if(q.status!=='in_progress'||(old&&JSON.stringify(values)===JSON.stringify(old))||(!old&&!selected.length&&!overall&&!free.trim()&&!dislikes.trim()))return;
   const row={question_id:c.id,question_version:c.version,action:'answer',selected_options:selected,overall,free_text:free,dislikes,raw_text:JSON.stringify({操作:'总提交',选择:selected.map(id=>c.options.find(o=>o.id===id).text),整体:overall,补充:free,不喜欢:dislikes})};
   if(c.answer_event_ids.length)row.supersedes_event=c.answer_event_ids.at(-1);answers.push(row);
  });
  try{const result=await api('/api/submit',{revision:q.revision,answers});await load();document.querySelector('#submission-message').textContent=result.message;document.querySelector('#notice').textContent=result.message;document.querySelector('#submission').scrollIntoView({behavior:'smooth',block:'center'})}
  catch(e){document.querySelector('#submission-message').textContent=e.message+'；请保留当前输入并重新读取已保存进度后重试。'}finally{button.disabled=false}
 };
}
function renderReview(){const r=state.review,root=document.querySelector('#review');if(!r){root.innerHTML='';return}root.innerHTML='<h2>本轮反馈与偏好整理</h2><p>'+esc(r.message)+'</p>'+r.proposals.map(p=>'<article><h3>'+esc(p.module)+' · '+esc(p.status)+'</h3><p>'+esc(p.reason)+'</p><details><summary>审阅完整拟写入正文与适用范围</summary><pre style="white-space:pre-wrap">'+esc(p.content)+'</pre></details>'+(p.status==='pending'?(p.stale?'<p>模块已变化，请助手重读并重新整理；旧提案不会覆盖新内容。</p>':'<button data-approve="'+esc(p.id)+'">同意完整正文，采用此项长期偏好</button>')+'<button data-defer="'+esc(p.id)+'">暂缓此项</button>':'')+'</article>').join('')+(r.notes.length?'<h3>保留的补充与待提炼事项 · '+esc(r.notes_state)+'</h3>'+r.notes.map(n=>'<p>'+esc(n.free_text)+' '+esc(n.dislikes)+'</p>').join('')+'<p>这些原话已保存在恢复清单中，由助手继续提炼，不自动扩大为长期规则。</p>':'');for(const [attr,decision] of [['data-approve','apply'],['data-defer','deferred']])root.querySelectorAll('['+attr+']').forEach(b=>b.onclick=()=>{const p=r.proposals.find(p=>p.id===b.getAttribute(attr));act('/api/review',{id:p.id,sha256:p.sha256,decision})})}
let refreshing=false;let revisionKey=null;
setInterval(async()=>{if(refreshing||!state)return;refreshing=true;try{const next=await api('/api/revision');if(next.signature!==revisionKey){revisionKey=next.signature;await load()}}catch(e){document.querySelector('#notice').textContent='正在等待工作台恢复连接；未提交输入仍保留在当前页面。'}finally{refreshing=false}},2000);
load().catch(e=>document.querySelector('#notice').textContent=e.message);
</script></html>'''


def submit_questionnaire(store, qid, data):
    """Save visible drafts, then acknowledge only actual whole-batch completion."""
    doc = store.read(questionnaires.location(qid))
    store.assert_revision(doc, data['revision'])
    rows = data.get('answers', [])
    require(isinstance(rows, list), '回答格式无效')
    if rows:
        questionnaires.answer(store, qid, {'source': '用户在本机工作台点击总提交', 'answers': rows}, data['revision'])
    doc = store.read(questionnaires.location(qid))
    completed = doc['status'] == 'completed'
    if completed:
        review_queue.prepare(store, qid)
    pending = sum(q['state'] not in {'answered', 'skipped'} for q in doc['questions'])
    unprepared = len(questionnaires.unprepared(doc))
    message = ('您已经完成问卷，可关闭侧边聊天。答案已保存并预固定；候选偏好仍需单独确认。'
               if completed else f'当前填写内容已保存，整批尚未完成：{unprepared} 张待准备，{pending} 题待回答或跳过。请继续填写；已暂停或结束的问卷请先恢复。')
    return {'completed': completed, 'message': message, 'pending': pending, 'unprepared': unprepared}


def make_server(store, qid=None, port=0, experiment_id=None):
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, value, code=200, mime='application/json; charset=utf-8'):
            data = value if isinstance(value, bytes) else (value if isinstance(value, str) else dumps(value)).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', mime)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self'; frame-ancestors 'none'")
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def dispatch(self, post=False):
            try:
                url = urlsplit(self.path)
                query = parse_qs(url.query)
                expected_host = f'127.0.0.1:{self.server.server_port}'
                require(self.headers.get('Host') == expected_host, 'Host 无效')
                require(secrets.compare_digest(query.get('token', [''])[0], token), '本次工作台访问令牌无效')
                if post:
                    require(self.headers.get('Origin') == f'http://{expected_host}', '只接受本工作台提交')
                    length = int(self.headers.get('Content-Length', '0'))
                    require(0 < length <= 131072, '提交长度无效')
                    data = json.loads(self.rfile.read(length))
                    with store.lock():
                        if url.path == '/api/onboard':
                            require(data['mode'] in {'light', 'standard', 'deep'}, '模式无效')
                            settings = copy.deepcopy(store.read('config/user-settings.json'))
                            settings['revision'] = data['revision'] + 1
                            settings['onboarding']['completed'] = True
                            settings['interaction']['mode'] = data['mode']
                            settings['interaction']['clarification_questions'] = {'light': 1, 'standard': 2, 'deep': 4}[data['mode']]
                            result = runtime.configure(store, settings, data['revision'], '用户点击交流模式：'+data['mode'], '本机交互工作台')
                        elif url.path == '/api/answer':
                            require(qid is not None, '未选择问卷')
                            result = questionnaires.answer(store, qid, {'source': '用户在本机交互工作台点击提交', 'answers': data['answers']}, data['revision'])
                        elif url.path == '/api/submit':
                            require(qid is not None, '未选择问卷')
                            result = submit_questionnaire(store, qid, data)
                        elif url.path == '/api/experiment-answer':
                            require(experiment_id is not None, '未选择创作试验')
                            result = creative.answer(store, experiment_id, data, data['revision'])
                        elif url.path == '/api/control':
                            require(qid is not None, '未选择问卷')
                            result = questionnaires.control(store, qid, data['action'], data['revision'], '本机交互工作台', '用户点击：'+data['action'])
                        elif url.path == '/api/review':
                            require(qid is not None, '未选择问卷')
                            result = review_queue.decide(store, qid, data['id'], data['sha256'], data['decision'])
                        else:
                            raise LabError('未知操作')
                        runtime.checkpoint(store)
                    return self.respond(result)
                require(not store.path('state/write.lock').exists() and not store.path('state/pending-transaction.json').exists(), '写入或事务恢复中，请稍后重试')
                if url.path == '/':
                    return self.respond(experiment_ui.page(PAGE) if experiment_id else PAGE, mime='text/html; charset=utf-8')
                if url.path == '/api/experiment':
                    require(experiment_id is not None, '未选择创作试验')
                    return self.respond(creative.view(store, experiment_id, query.get('reveal') == ['1']))
                if url.path == '/api/revision':
                    # Idle polling reads metadata only; no image hashing or evidence parsing.
                    paths = [store.path('config/user-settings.json'), store.path('knowledge/feedback.jsonl')]
                    if qid:
                        paths.append(store.path(questionnaires.location(qid)))
                    for folder in ('preferences', 'state/module-proposals', 'state/module-history', 'state/questionnaire-reviews'):
                        paths.extend(sorted(store.path(folder).glob('*')))
                    signature = [(str(p.relative_to(store.root)), p.stat().st_mtime_ns, p.stat().st_size) for p in paths if p.is_file()]
                    return self.respond({'signature': digest(repr(signature).encode())})
                if url.path == '/api/state':
                    questionnaire = None
                    if qid:
                        doc = store.read(questionnaires.location(qid))
                        questionnaire = questionnaires.view(store, qid, query.get('all') == ['1'] or doc['status'] in {'completed', 'ended'})
                        events = {e['id']: e for e in store.events()}
                        for card in questionnaire['cards']:
                            card['saved_answer'] = events.get(card['answer_event_ids'][-1]) if card['answer_event_ids'] else None
                    return self.respond({'settings': store.read('config/user-settings.json'), 'questionnaire': questionnaire,
                                         'review': review_queue.view(store, qid) if qid and doc['status'] == 'completed' else None})
                if url.path in {'/image', '/trial-image'}:
                    sid = query.get('sample', [''])[0]
                    if url.path == '/image':
                        require(qid is not None, '未选择问卷')
                        require(any(q['sample_id'] == sid for q in store.read(questionnaires.location(qid))['questions']), '图片不属于本次问卷')
                    else:
                        require(experiment_id is not None, '未选择创作试验')
                        doc = store.read(creative.location(experiment_id))
                        require(any(r['sample_id'] == sid for v in doc['variants'] for r in v['results']), '图片不属于本次试验')
                    rel = store.current_image(sid)
                    require(rel is not None, '图片缺失或已变化')
                    image = store.path(rel)
                    mime = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif'}.get(image.suffix.lower())
                    require(mime, '本工作台暂不支持此图片格式，请转换为 PNG/JPEG/WebP/GIF')
                    return self.respond(image.read_bytes(), mime=mime)
                raise LabError('未知地址')
            except (LabError, ValueError, KeyError, TypeError, OSError) as exc:
                self.respond({'error': str(exc)}, 409)

        def do_GET(self): self.dispatch()
        def do_POST(self): self.dispatch(True)

    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    return server, f'http://127.0.0.1:{server.server_port}/?token={token}'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', default=str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    parser.add_argument('--id')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--experiment', help='三路对比或新题材验证的试验 ID')
    args = parser.parse_args()
    store = Store(args.root)
    if args.id:
        questionnaires.view(store, args.id)
        if store.read(questionnaires.location(args.id))['status'] == 'completed':
            with store.lock():
                review_queue.prepare(store, args.id)
                runtime.checkpoint(store)
    if args.experiment: creative.view(store, args.experiment)
    server, url = make_server(store, args.id, args.port, args.experiment)
    print(url, flush=True)
    print('保持此终端运行；Ctrl+C 停止。已提交答案持久保存，未提交输入不会自动保存。', flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()


if __name__ == '__main__':
    import sys
    if hasattr(sys.stdout, 'reconfigure'): sys.stdout.reconfigure(encoding='utf-8')
    main()
