"use client";
import {Fragment,useEffect,useMemo,useRef,useState} from "react";
import raw from "./review-fixtures.json";
import "./review.css";

type Verdict="supported"|"contradicted"|"insufficient_evidence";
type Claim={id:string;topic:string;text:string;citation:string;quote:string;lexical:"review_required"|"flagged";
  nli:{verdict:Verdict;entailment:number;contradiction:number;conflict?:string};conditional:boolean;note:string;expected_status:string};
type Passage={passage_id:string;document_id:string;title:string;heading_path:string[];text:string;version:string;
  published_on:string;retrieved_at:string;sha256_digest:string};
type Case={case_id:string;label:string;fields:{label:string;value:string}[];queries:{topic:string;query:string}[];
  retrieved:string[];claims:Claim[]};
type Status="review"|"flagged"|"blocked";
type Decision="verified"|"rejected"|"discuss";
type Mark={start:number;end:number;kind:"active"|"conflict"|"other";n:number};

const data=raw as unknown as {notice:string;passages:Passage[];cases:Case[]};
const passages=new Map(data.passages.map(p=>[p.passage_id,p]));
const STORAGE="evidence-review-decisions-v1";

const STATUS_LABEL:Record<Status,string>={review:"Ready for review",flagged:"Flagged",blocked:"Blocked"};
const DECISION_LABEL:Record<Decision,string>={verified:"Verified against source",rejected:"Rejected",discuss:"Needs discussion"};

function quoteRange(passage:Passage|undefined,quote:string):[number,number]|null{
  if(!passage) return null;
  const start=passage.text.indexOf(quote);
  return start<0?null:[start,start+quote.length];
}

/** Mirrors the pipeline: a missing quote blocks; any failed check flags; nothing auto-approves. */
function statusOf(claim:Claim):Status{
  if(!quoteRange(passages.get(claim.citation),claim.quote)) return "blocked";
  if(claim.lexical!=="review_required"||claim.nli.verdict!=="supported"||claim.conditional) return "flagged";
  return "review";
}

function checks(claim:Claim){
  const found=!!quoteRange(passages.get(claim.citation),claim.quote);
  const nli=claim.nli.verdict==="supported"?{ok:true,severe:false,text:`Supports · ${claim.nli.entailment.toFixed(2)}`}
    :claim.nli.verdict==="contradicted"?{ok:false,severe:true,text:`Contradicts · ${claim.nli.contradiction.toFixed(2)}`}
    :{ok:false,severe:false,text:"Not established"};
  return [
    {key:"quote",label:"Quote",ok:found,severe:!found,text:found?"Found in source":"Not in source"},
    {key:"words",label:"Words",ok:claim.lexical==="review_required",severe:false,text:claim.lexical==="review_required"?"All present":"Missing words"},
    {key:"nli",label:"Meaning",ok:nli.ok,severe:nli.severe,text:nli.text},
    ...(claim.conditional?[{key:"cond",label:"Condition",ok:false,severe:false,text:"Applies only if…"}]:[]),
  ];
}

/** Split text into segments so overlapping highlights render with a clear priority. */
function segments(text:string,marks:Mark[]){
  const cuts=[...new Set([0,text.length,...marks.flatMap(m=>[m.start,m.end])])].sort((a,b)=>a-b);
  const rank={active:3,conflict:2,other:1};
  return cuts.slice(0,-1).map((start,i)=>{
    const end=cuts[i+1];
    const top=marks.filter(m=>m.start<=start&&m.end>=end).sort((a,b)=>rank[b.kind]-rank[a.kind])[0];
    const badges=marks.filter(m=>m.start===start&&m.kind!=="conflict");
    return {start,text:text.slice(start,end),mark:top,badges};
  }).filter(s=>s.text.length>0);
}

function TableText({text}:{text:string}){
  const rows=text.split("\n").filter(l=>l.startsWith("|")).map(l=>l.split("|").map(c=>c.trim()).filter(Boolean));
  if(!rows.length) return <p className="rv-passage-text">{text}</p>;
  return <table className="rv-table"><thead><tr>{rows[0].map(c=><th key={c}>{c}</th>)}</tr></thead>
    <tbody>{rows.slice(1).map((r,i)=><tr key={i}>{r.map((c,j)=><td key={j}>{c}</td>)}</tr>)}</tbody></table>;
}

function loadDecisions():Record<string,{decision:Decision|null;note:string}>{
  try{return JSON.parse(localStorage.getItem(STORAGE)||"{}");}catch{return {};}
}

export default function EvidenceReview(){
  const [caseIndex,setCaseIndex]=useState(0);
  const [selected,setSelected]=useState(0);
  const [decisions,setDecisions]=useState<Record<string,{decision:Decision|null;note:string}>>({});
  const [hovered,setHovered]=useState<number|null>(null);
  const activeMarkRef=useRef<HTMLElement>(null);

  const current=data.cases[caseIndex];
  const claims=current.claims;
  const claim=claims[selected];
  const passage=passages.get(claim.citation);
  const key=(c:Claim)=>`${current.case_id}:${c.id}`;
  const statuses=useMemo(()=>claims.map(statusOf),[claims]);

  useEffect(()=>{setDecisions(loadDecisions());},[]);
  useEffect(()=>{try{localStorage.setItem(STORAGE,JSON.stringify(decisions));}catch{}},[decisions]);
  useEffect(()=>{activeMarkRef.current?.scrollIntoView({block:"nearest",behavior:"smooth"});},[caseIndex,selected]);

  const select=(i:number)=>setSelected(i);
  const switchCase=(i:number)=>{setCaseIndex(i);setSelected(0);setHovered(null);};

  const decide=(c:Claim,decision:Decision)=>setDecisions(d=>{
    const prev=d[key(c)];
    return {...d,[key(c)]:{decision:prev?.decision===decision?null:decision,note:prev?.note??""}};
  });
  const setNote=(c:Claim,note:string)=>setDecisions(d=>({...d,[key(c)]:{decision:d[key(c)]?.decision??null,note}}));

  useEffect(()=>{
    const onKey=(e:KeyboardEvent)=>{
      const target=e.target as HTMLElement;
      if(["TEXTAREA","INPUT"].includes(target.tagName)||e.metaKey||e.ctrlKey||e.altKey) return;
      if(e.key==="ArrowDown"||e.key==="j"){e.preventDefault();setSelected(s=>Math.min(s+1,claims.length-1));}
      else if(e.key==="ArrowUp"||e.key==="k"){e.preventDefault();setSelected(s=>Math.max(s-1,0));}
      else if(e.key==="v"&&canVerify(claim)) decide(claim,"verified");
      else if(e.key==="r") decide(claim,"rejected");
      else if(e.key==="d") decide(claim,"discuss");
    };
    window.addEventListener("keydown",onKey);
    return ()=>window.removeEventListener("keydown",onKey);
  });

  const canVerify=(c:Claim)=>{
    const s=statusOf(c);
    return s==="review"||(s==="flagged"&&!!decisions[key(c)]?.note.trim());
  };

  // Highlights for the passage on screen: this statement's quote, its conflicting
  // sentence, and quotes from other statements that cite the same passage.
  const marks:Mark[]=useMemo(()=>{
    if(!passage) return [];
    const list:Mark[]=[];
    claims.forEach((c,i)=>{
      if(c.citation!==passage.passage_id) return;
      const range=quoteRange(passage,c.quote);
      if(range) list.push({start:range[0],end:range[1],kind:i===selected?"active":"other",n:i+1});
    });
    const conflict=claim.nli.conflict&&quoteRange(passage,claim.nli.conflict);
    if(conflict) list.push({start:conflict[0],end:conflict[1],kind:"conflict",n:selected+1});
    return list;
  },[passage,claims,claim,selected]);

  const cited=new Set(claims.map(c=>c.citation));
  const unused=current.retrieved.filter(id=>!cited.has(id)).map(id=>passages.get(id)).filter(Boolean) as Passage[];
  const counts={review:0,flagged:0,blocked:0} as Record<Status,number>;
  statuses.forEach(s=>counts[s]++);
  const decided=claims.filter(c=>decisions[key(c)]?.decision).length;

  const exportDecisions=()=>{
    const rows=data.cases.flatMap(cs=>cs.claims.map(c=>({case_id:cs.case_id,claim_id:c.id,statement:c.text,
      citation:c.citation,automated_status:statusOf(c),decision:decisions[`${cs.case_id}:${c.id}`]?.decision??null,
      note:decisions[`${cs.case_id}:${c.id}`]?.note??""})));
    const blob=new Blob([JSON.stringify({exported_at:new Date().toISOString(),notice:data.notice,rows},null,2)],{type:"application/json"});
    const url=URL.createObjectURL(blob);
    const a=document.createElement("a");a.href=url;a.download="evidence-review-decisions.json";a.click();
    URL.revokeObjectURL(url);
  };

  const status=statuses[selected];
  const range=quoteRange(passage,claim.quote);

  const sourceCard=(inline:boolean)=>(
    <div className="rv-source-card" key={`${current.case_id}:${claim.id}`}>
          <p className="rv-source-for">Source for statement <span className={`rv-num rv-num-sm rv-${status}`}>{selected+1}</span></p>
          {passage?<>
            <p className="rv-crumbs">{passage.heading_path.map((h,i)=><Fragment key={h}>{i>0&&<span aria-hidden> › </span>}<span>{h}</span></Fragment>)}</p>
            <h2>{passage.title}</h2>
            <p className="rv-meta">Version {passage.version} · Published {passage.published_on} · Retrieved {passage.retrieved_at}</p>

            {!range&&<div className="rv-missing"><strong>Quote not found in this passage.</strong>
              <p>The statement claims to quote:</p><blockquote>{claim.quote}</blockquote>
              <p>That text does not appear in the source below, so the statement is blocked.</p></div>}

            <p className="rv-passage-text">
              {segments(passage.text,marks).map(seg=>{
                const m=seg.mark;
                const content=<>{seg.badges.map(b=><sup key={b.n} className={`rv-tag rv-tag-${b.kind}`}>{b.n}</sup>)}{seg.text}</>;
                if(!m) return <Fragment key={seg.start}>{content}</Fragment>;
                return <mark key={seg.start} ref={!inline&&m.kind==="active"&&seg.start===m.start?activeMarkRef:undefined}
                  className={`rv-mark rv-mark-${m.kind}`} onMouseEnter={()=>m.kind==="other"&&setHovered(m.n)} onMouseLeave={()=>setHovered(null)}
                  onClick={()=>m.kind==="other"&&select(m.n-1)}
                  title={m.kind==="active"?`Quoted by statement ${m.n}`:m.kind==="conflict"?`Contradicts statement ${m.n}`:`Quoted by statement ${m.n} (click to open)`}>{content}</mark>;
              })}
            </p>

            <ul className="rv-legend" aria-label="Highlight key">
              <li><i className="rv-mark-active"/>Quoted by this statement</li>
              {marks.some(m=>m.kind==="conflict")&&<li><i className="rv-mark-conflict"/>Contradicts this statement</li>}
              {marks.some(m=>m.kind==="other")&&<li><i className="rv-mark-other"/>Quoted by another statement</li>}
            </ul>
            <dl className="rv-provenance">
              <div><dt>Passage</dt><dd><code>{passage.passage_id}</code></dd></div>
              <div><dt>Checksum</dt><dd><code title={passage.sha256_digest}>{passage.sha256_digest.slice(0,16)}…</code></dd></div>
              <div><dt>Source</dt><dd>Fictional document, no source page</dd></div>
            </dl>
          </>:<p className="rv-missing">The cited passage was not among the retrieved evidence.</p>}
        </div>
  );

  return <main className="rv-shell">
    <header className="rv-top">
      <a href="/" className="rv-brand">AI <span>REGIMEN</span></a>
      <div className="rv-top-right"><span className="rv-pill">Prototype · fictional data</span><a href="/demo">Guided demo</a><a href="/judge/overview">Research overview ↗</a></div>
    </header>

    <section className="rv-hero">
      <p className="rv-eyebrow">Evidence review</p>
      <h1>Every statement, <em>traced to its source.</em></h1>
      <p>Select a statement to see the exact guideline text it relies on, highlighted in place, with the result of each automated check. Nothing is approved automatically: you decide.</p>
    </section>

    <p className="rv-notice" role="note"><strong>Interface prototype.</strong> {data.notice} The app does not yet generate statements; these are hand-written examples of what it will show.</p>

    <nav className="rv-tabs" aria-label="Fictional cases">
      {data.cases.map((c,i)=><button key={c.case_id} className={i===caseIndex?"selected":""} aria-pressed={i===caseIndex} onClick={()=>switchCase(i)}>
        <span>{c.case_id}</span>{c.label}</button>)}
    </nav>

    <section className="rv-case" aria-label="Case summary">
      <dl className="rv-fields">{current.fields.map(f=><div key={f.label}><dt>{f.label}</dt><dd>{f.value}</dd></div>)}</dl>
      <div className="rv-queries"><span>Searched for</span>{current.queries.map(q=><code key={q.topic} title={q.query}>{q.topic}</code>)}</div>
    </section>

    <div className="rv-summary" role="status">
      <div><strong className="rv-c-review">{counts.review}</strong> ready for review</div>
      <div><strong className="rv-c-flagged">{counts.flagged}</strong> flagged</div>
      <div><strong className="rv-c-blocked">{counts.blocked}</strong> blocked</div>
      <div className="rv-progress"><span>{decided} / {claims.length} decided</span><i><b style={{width:`${decided/claims.length*100}%`}}/></i></div>
    </div>

    <div className="rv-split">
      <ol className="rv-claims" aria-label="Generated statements">
        {claims.map((c,i)=>{
          const s=statuses[i];const d=decisions[key(c)];const p=passages.get(c.citation);
          const active=i===selected;
          return <li key={key(c)} className={`rv-claim rv-${s}${active?" active":""}${hovered===i+1?" linked":""}`}>
            <button className="rv-claim-main" onClick={()=>select(i)} aria-current={active} aria-describedby={`chk-${c.id}`}>
              <span className="rv-num">{i+1}</span>
              <span className="rv-claim-body">
                <span className="rv-claim-head"><span className={`rv-status rv-status-${s}`}>{STATUS_LABEL[s]}</span>
                  {d?.decision&&<span className={`rv-decided rv-decided-${d.decision}`}>{DECISION_LABEL[d.decision]}</span>}</span>
                <span className="rv-claim-text">{c.text}</span>
                <span className="rv-claim-source">§ {p?p.heading_path.join(" › "):"Unknown passage"}</span>
              </span>
            </button>
            <ul className="rv-checks" id={`chk-${c.id}`}>
              {checks(c).map(k=><li key={k.key} className={k.ok?"ok":k.severe?"bad severe":"bad"}><span aria-hidden>{k.ok?"✓":"!"}</span>{k.label}: {k.text}</li>)}
            </ul>
            {active&&<div className="rv-claim-detail">
              <p className="rv-why">{c.note}</p>
              <div className="rv-inline-source">{sourceCard(true)}</div>
              <div className="rv-actions" role="group" aria-label="Your decision">
                <button className={d?.decision==="verified"?"on":""} aria-pressed={d?.decision==="verified"} disabled={!canVerify(c)}
                  title={s==="blocked"?"The quote is not in the source, so this cannot be verified":s==="flagged"&&!d?.note?"Add a note to verify a flagged statement":undefined}
                  onClick={()=>decide(c,"verified")}>Verify <kbd>v</kbd></button>
                <button className={d?.decision==="rejected"?"on":""} aria-pressed={d?.decision==="rejected"} onClick={()=>decide(c,"rejected")}>Reject <kbd>r</kbd></button>
                <button className={d?.decision==="discuss"?"on":""} aria-pressed={d?.decision==="discuss"} onClick={()=>decide(c,"discuss")}>Discuss <kbd>d</kbd></button>
              </div>
              <label className="rv-note"><span className="rv-note-label">Note{s==="flagged"&&<em> · required to verify a flagged statement</em>}</span>
                <textarea rows={2} value={d?.note??""} onChange={e=>setNote(c,e.target.value)} placeholder="Why you verified, rejected or want to discuss this"/></label>
            </div>}
          </li>;})}
      </ol>

      <aside className="rv-source" aria-live="polite" aria-label="Source passage">
        {sourceCard(false)}
      </aside>
    </div>

    {unused.length>0&&<details className="rv-unused">
      <summary>Retrieved but not cited <span>{unused.length}</span></summary>
      <p className="rv-muted">Passages the search returned that no statement relies on. Worth a glance: something relevant may have been left out.</p>
      {unused.map(p=><article key={p.passage_id}>
        <p className="rv-crumbs">{p.heading_path.join(" › ")}</p>
        {p.text.startsWith("[TABLE]")?<TableText text={p.text}/>:<p className="rv-passage-text">{p.text}</p>}
        <code>{p.passage_id}</code>
      </article>)}
    </details>}

    <footer className="rv-footer">
      <p className="rv-keys"><kbd>↑</kbd><kbd>↓</kbd> move between statements · <kbd>v</kbd> verify · <kbd>r</kbd> reject · <kbd>d</kbd> discuss</p>
      <button className="rv-secondary" onClick={exportDecisions}>Export decisions (JSON)</button>
    </footer>
    <p className="rv-disclaimer">Research prototype. Statements report what a guideline says; they are not treatment recommendations for a patient. Decisions are saved only in this browser.</p>
  </main>;
}
