"""Clickable, persistent pairwise feedback in the existing local workbench."""

SECTION = '<section id="experiments"><h2>创作对比</h2><p>正在读取试验…</p></section>'
SCRIPT = r'''<script>
let trialState, revealMethods=false;
async function trialApi(path,data){let r=await fetch(path+'?token='+encodeURIComponent(token)+(revealMethods?'&reveal=1':''),{method:data?'POST':'GET',headers:{'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});let value=await r.json();if(!r.ok)throw Error(value.error);return value}
async function drawTrial(){
 const draft={};document.querySelectorAll('[data-pair]').forEach(a=>draft[a.dataset.pair]={choice:a.querySelector('.trial-choice').value,target:a.querySelector('.trial-target').value,reason:a.querySelector('.trial-reason').value});
 trialState=await trialApi('/api/experiment');const d=trialState;
 document.querySelector('#experiments').innerHTML='<h2>'+(d.kind==='transfer'?'新题材偏好验证':'三种提示词方法对比')+'</h2><p>'+esc(d.brief)+'</p><p>目标题材：'+esc(d.target_domain)+' · '+esc(d.status)+' · 版本 '+d.revision+'</p><p>可选更喜欢左边、右边、差不多、都不喜欢、不确定或跳过。文字比较不能证明实际出图质量，反馈不会自动修改长期偏好。</p><button id="reveal-trial">'+(revealMethods?'隐藏方法':'查看方法（会影响盲评）')+'</button><div id="trial-note" role="status"></div>'+d.pairs.map(p=>'<article data-pair="'+esc(p.id)+'"><h3>'+esc(p.id)+'</h3><div class="trial-grid">'+p.variants.map(v=>'<div><h4>方案 '+esc(v.label)+(v.mode?' · '+esc(v.mode):'')+'</h4>'+(v.image_available?'<a target="_blank" rel="noopener" href="/trial-image?token='+encodeURIComponent(token)+'&sample='+encodeURIComponent(v.sample_id)+'"><img alt="方案 '+esc(v.label)+' 结果图" src="/trial-image?token='+encodeURIComponent(token)+'&sample='+encodeURIComponent(v.sample_id)+'"><br>打开结果原图</a>':'<p>尚无可用结果图，本方案当前只展示提示词。</p>')+'<pre class="trial-prompt">'+esc(v.prompt)+'</pre></div>').join('')+'</div><label>这次在评价什么？<select class="trial-target"><option value="prompt">提示词 / 创作方案</option><option value="image" '+(p.variants.every(v=>v.image_available)?'':'disabled')+'>双方实际结果图</option></select></label><label>你的选择<select class="trial-choice"><option value="">请选择</option><option value="left">更喜欢左边 '+esc(p.variants[0].label)+'</option><option value="right">更喜欢右边 '+esc(p.variants[1].label)+'</option><option value="tie">差不多</option><option value="neither">都不喜欢</option><option value="unsure">暂时不确定</option><option value="skip">跳过</option></select></label><label>为什么？也可以只说大致感受<textarea class="trial-reason" placeholder="喜欢哪个视觉关系？不喜欢哪里？有没有偏离你的想法，或太像参考图？"></textarea></label><button class="trial-submit">保存本组选择</button><p class="trial-saved"></p></article>').join('')+(d.status==='draft'?'<p>助手尚未发布各分支提示词，发布后这里会出现可比较方案。</p>':'');
 document.querySelector('#reveal-trial').onclick=()=>{if(!revealMethods&&!confirm('揭示方法可能影响你的选择。仍要查看吗？'))return;revealMethods=!revealMethods;drawTrial().catch(trialError)};
 document.querySelectorAll('[data-pair]').forEach(a=>{
  const p=d.pairs.find(p=>p.id===a.dataset.pair),last=p.current_answers.at(-1),saved=last?{choice:last.choice,target:last.target,reason:last.reason||''}:null,values=draft[p.id]||saved;
  if(values){a.querySelector('.trial-choice').value=values.choice;a.querySelector('.trial-target').value=values.target;a.querySelector('.trial-reason').value=values.reason}
  a.querySelector('.trial-saved').textContent=last?'已保存：'+last.choice+'（'+(last.target==='image'?'结果图':'提示词')+'）。可修正，历史会保留。':'尚无针对当前展示内容的回答。';
  a.querySelector('.trial-submit').onclick=async()=>{const choice=a.querySelector('.trial-choice').value,target=a.querySelector('.trial-target').value,reason=a.querySelector('.trial-reason').value;if(!choice){document.querySelector('#trial-note').textContent='请先选择，也可以选不确定或跳过。';return}
   const payload={pair_id:p.id,choice,target,reason,methods_revealed:revealMethods,fingerprint:p.fingerprints[target],source:'用户在本机工作台点击对比提交',raw_text:JSON.stringify({方案:p.variants.map(v=>v.label),选择:choice,评价对象:target,补充:reason}),supersedes_event:p.latest_event_ids[target]||null};
   try{await trialApi('/api/experiment-answer',{revision:d.revision,...payload});await drawTrial();document.querySelector('#trial-note').textContent='已保存到项目，可关闭页面后继续；其他未提交输入仍需单独保存。'}catch(e){trialError(e)}
  };
 });
}
function trialError(e){let n=document.querySelector('#trial-note')||document.querySelector('#experiments');n.textContent=e.message+'；本次输入未确认保存。请保留输入，重新读取进度后再提交。'}
drawTrial().catch(trialError);
</script>'''


def page(base):
    base = base.replace('</style>', '.trial-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.trial-prompt{white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.6 system-ui;background:#f4f4f0;padding:14px}button:disabled{opacity:.5;cursor:default}@media(max-width:650px){.trial-grid{grid-template-columns:1fr}}</style>')
    return base.replace('<main id="cards"></main>', '<main id="cards"></main>'+SECTION) + SCRIPT
