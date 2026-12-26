const $ = id => document.getElementById(id);
const local = document.documentElement.dataset.mode === 'local';
const sample = [
  {id:'r1',agent:'Delivery review',task:'Share the reconciliation report',state:'waiting',tokens:1550,gate:'review-1',
    proposal:{action:'draft_update',audience:'Operations',message:'All 18 reports have matching receipts.'},
    events:[['09:31:00','Compared 18 reports with receipt IDs'],['09:31:02','Prepared a two-line update'],['09:31:03','Review requested']]},
  {id:'r2',agent:'Report writer',task:'Prepare the daily summary',state:'running',tokens:425,
    events:[['09:28:04','Read yesterday’s activity log']]},
  {id:'r3',agent:'Inventory',task:'Compare warehouse counts',state:'completed',tokens:814,
    events:[['09:21:00','Matched 84 inventory records'],['09:21:09','Run complete']]}
];
let rows = [], selected, signature, inFlight=false;
const labels = {waiting:'Needs review', approved:'Approved', rejected:'Rejected',
  completed:'Completed', running:'Running', failed:'Failed'};
function badge(node, state) {
  node.className=['waiting','rejected','failed'].includes(state)?'pill':'hint';
  node.dataset.state=state;
  node.textContent=labels[state];
}
function say(msg) {
  $('notice').textContent=msg;
  $('notice').hidden=!msg;
}
function render() {
  $('workspace').setAttribute('aria-busy','false');
  const current=rows.find(row=>row.id===selected) || rows[0];
  const focused=document.activeElement?.closest('#list button')?.dataset.run;
  const scroll=$('list').scrollTop;
  selected=current?.id;
  for (const state of ['waiting','running','completed'])
    $(state).textContent=rows.filter(row=>row.state===state).length;
  $('tokens').textContent=rows.reduce((sum,row)=>sum+row.tokens,0).toLocaleString('en-US');
  $('total').textContent=rows.length+' shown';
  $('list').replaceChildren();
  for (const row of rows) {
    const button=document.createElement('button'), head=document.createElement('span');
    const agent=document.createElement('b'), state=document.createElement('span'), task=document.createElement('small');
    agent.textContent=row.agent;
    badge(state,row.state);
    task.textContent=row.task;
    head.className='line';head.append(agent,state);
    button.append(head,task);
    button.dataset.run=row.id;
    button.setAttribute('aria-pressed',String(row===current));
    button.onclick=()=>{selected=row.id;say('');render();};
    $('list').append(button);
    if (button.dataset.run===focused) button.focus({preventScroll:true});
  }
  $('list').scrollTop=scroll;
  $('proposal').hidden=!current?.proposal;
  $('state').hidden=!current;
  $('history').replaceChildren();
  $('agent').textContent=current?.agent || '';
  $('task').textContent=current?.task || 'Waiting for your first run';
  $('activity').hidden=!current;
  if (!current) return;
  badge($('state'),current.state);
  $('payload').textContent=JSON.stringify(current.proposal,null,2);
  $('decide').hidden=current.state!=='waiting';
  $('explanation').textContent=current.state==='waiting'
    ? 'Approval lets one worker claim this exact action. Rejection stops the run.'
    : current.state==='approved' ? (local?'Waiting for one worker to claim the action.':'Approved in this simulation. No external action runs.')
    : 'Rejected. The worker cannot claim this action.';
  for (const [id, choice] of [['approve','approved'],['reject','rejected']]) {
    $(id).onclick=()=>decide(current.id,current.gate,choice);
  }
  for (const item of [...current.events].reverse()) {
    const li=document.createElement('li'), time=document.createElement('time'), note=document.createElement('span');
    time.textContent=local ? item.at.slice(11,19) : item[0];
    note.textContent=local ? item.note : item[1];
    li.append(time,note);$('history').append(li);
  }
}

async function refresh() {
  if (inFlight) return;
  inFlight=true;
  try {
    const response=await fetch('/api/runs',{cache:'no-store'});
    if (!response.ok) throw new Error();
    const data=await response.json();
    $('workspace').hidden=false;
    const next=JSON.stringify(data);
    if (next!==signature) {rows=data;signature=next;render();}
    if ($('notice').textContent.startsWith('Disconnected')) say('');
  } catch {
    say('Disconnected. Check the local server.');
    if (!signature) $('workspace').hidden=true;
  }
  finally {inFlight=false;}
}

async function decide(id, gate, decision) {
  if (inFlight) {say('Refreshing. Please try again.');return;}
  const row=rows.find(r=>r.id===id && r.gate===gate && r.state==='waiting');
  if (!row) return;
  if (!local) {
    row.state=decision;
    row.events.push(['09:32:00','Reviewer '+decision+' the action']);
    render();return;
  }
  inFlight=true;
  $('approve').disabled=$('reject').disabled=true;
  try {
    const response=await fetch('/api/decisions',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id,gate,decision})});
    if (response.status===409) say('Another reviewer already handled this request.');
    else if (response.ok) say('Decision recorded.');
    else throw new Error();
  } catch {say('Could not confirm the decision. Check the latest state before retrying.');}
  finally {inFlight=false;$('approve').disabled=$('reject').disabled=false;}
  await refresh();
}

if (local) {
  $('mode').textContent='Local SQLite · Last 100 runs, pending first · UTC';
  $('reset').hidden=true;
  await refresh();
  setInterval(refresh,2500);
} else {
  $('reset').onclick=()=>{rows=structuredClone(sample);selected=undefined;render();};
  $('reset').click();
}
