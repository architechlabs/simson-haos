// Configuration belongs to the HA instance. Never put credentials in Lovelace.
const styles=`
:host{display:block;--edge:var(--divider-color,#dedee6);--accent:var(--primary-color,#7367f1);color:var(--primary-text-color);font:14px/1.5 system-ui}
*{box-sizing:border-box}ha-card{overflow:hidden;background:var(--card-background-color)}
header,footer,.tools{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:14px 18px;border-bottom:1px solid var(--edge)}
header b{font-size:18px;margin-right:auto}small{color:var(--secondary-text-color);display:block}
button,input,select{font:inherit;color:inherit;background:var(--card-background-color);border:1px solid var(--edge);border-radius:9px;min-height:38px;padding:6px 10px;max-width:100%}
button{cursor:pointer;font-weight:550;transition:box-shadow .14s,background .14s}
button:active:not(:disabled){background:color-mix(in srgb,var(--accent) 14%,var(--card-background-color))}
button[aria-pressed=true].node{background:color-mix(in srgb,var(--accent) 9%,var(--card-background-color))}
.node b{display:block;text-overflow:ellipsis;overflow:hidden;white-space:nowrap}
button:focus-visible,input:focus-visible,select:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
footer [role=status]{border-left:3px solid var(--accent);padding-left:10px}
footer .warn[role=status]{border-color:var(--error-color)}
.tools{background:color-mix(in srgb,var(--accent) 3%,var(--card-background-color))}
@container(max-width:680px){button{min-height:44px}footer button{flex:auto}footer [role=status]{flex-basis:100%}.tools label{flex-basis:100%}}
button:hover,button:focus-visible,button[aria-pressed=true]{border-color:var(--accent);box-shadow:0 0 0 2px color-mix(in srgb,var(--accent) 20%,transparent)}
button.primary{background:var(--accent);color:var(--text-primary-color,#fff)}button:disabled{opacity:.5;cursor:default}
label{display:grid;gap:6px;min-width:0;flex:1 1 140px;font-size:13px}
.split{display:grid;grid-template-columns:minmax(0,1fr) 260px;min-height:420px}
.map{overflow:auto;background-color:var(--primary-background-color);background-image:radial-gradient(var(--edge) 1px,transparent 1px);background-size:16px 16px}
.world{position:relative;transform-origin:top left}svg{position:absolute;inset:0;pointer-events:none}
.node{position:absolute;touch-action:none;user-select:none;cursor:grab;text-align:left;width:166px;height:76px;box-shadow:0 4px 0 var(--edge),0 12px 22px #0001;padding:10px 13px}
.node small{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.node span{display:block;color:var(--accent);font-size:11px;letter-spacing:.06em;text-transform:uppercase}
.sequence{display:grid;gap:6px;list-style:none;padding:0;margin:0;counter-reset:step}
.sequence li{background:var(--primary-background-color);padding:9px;border-radius:10px;border:1px solid var(--edge);overflow-wrap:anywhere}
.sequence li b{font-size:13px;display:block;counter-increment:step}
.sequence li b::before{content:counter(step) " · ";color:var(--accent)}
.sequence li div{display:flex;gap:4px;margin-top:8px}
.sequence li button{flex:1;min-height:34px;padding:3px;font-size:12px}
.steps{display:flex;flex-wrap:wrap;gap:4px}
.steps button{flex:1;font-size:12px;padding:4px;min-height:34px}
aside{padding:16px;display:flex;flex-direction:column;gap:14px;border-left:1px solid var(--edge);overflow:auto}
footer{border:0;border-top:1px solid var(--edge)}footer div{flex:1;min-width:160px}
:host([expanded]){position:fixed;inset:0;z-index:9999;background:var(--card-background-color);overflow:auto}
:host([expanded]) .split{height:calc(100dvh - 255px);min-height:440px}
:host([expanded]) ha-card{min-height:100dvh;border:0}
p{margin:0}h3{margin:0;font-size:17px}.warn{color:var(--error-color)}
@media(prefers-reduced-motion:no-preference){.warn{animation:shake .24s ease-in-out}@keyframes shake{25%,75%{transform:translateX(3px)}50%{transform:translateX(-3px)}}}
@container(max-width:680px){.split{display:block;height:auto!important}.map{height:390px}aside{border-left:none;border-top:1px solid var(--edge)}}
video{width:100%;max-height:95dvh;object-fit:contain;background:#0f111b}
`;
const phases=["ringing","answered","missed","ended"];
const initial=()=>({camera:"",microphone:"browser",speaker:"browser",phone:"",output_phone:"",display:"",dashboard:"lovelace",view:"call-screen",viewer:"",actions:{},revision:0,layout:{}});
const title={input:"Incoming call",camera:"Video source",microphone:"Microphone",speaker:"Speaker",display:"TV display",events:"Actions"};
const points={input:[31,167],camera:[260,40],microphone:[260,166],speaker:[260,292],display:[490,42],events:[490,292]};
const rpc=(hass,op,values={})=>hass.callWS({type:"simson_v2/rooms",op,...values});
function el(parent,tag,text,cls){
 const e=document.createElement(tag);
 if(text)e.textContent=text;
 if(cls)e.className=cls;
 parent.append(e);return e;
}
function button(parent,text,fn,cls){
 const b=el(parent,"button",text,cls);b.type="button";b.onclick=fn;return b;
}
function select(parent,label,rows,value,fn){
 const field=el(parent,"label",label),input=el(field,"select");
 for(const [id,name] of rows)input.add(new Option(name,id));
 if(value&&!rows.some(([id])=>id===value))input.add(new Option("Unavailable · "+value,value));
 input.value=value;input.onchange=()=>fn(input.value);return input;
}
class RoomStudio extends HTMLElement{
 constructor(){super();this.attachShadow({mode:"open"});this.selected="input";this.zoom=1;this.phase="ringing"}
 setConfig(){}
 connectedCallback(){this.draw()}
 static getStubConfig(){return {type:"custom:simson-room-studio"}}
 getGridOptions(){return {columns:12,rows:"auto"}}
 set hass(hass){
   const change=this.h?.user?.id!==hass?.user?.id||this.h?.connection!==hass?.connection;
   this.h=hass;
   if(change){this.request=null;this.data=null;this.site=null;this.draft=null;this.draw();if(hass?.user?.is_admin)void this.load()}
 }
 async load(){
   const h=this.h,request=this.request=Symbol();
   try{
    const data=await rpc(h,"list");
    if(this.request!==request||this.h.user.id!==h.user.id||!this.h.user.is_admin)return;
    this.data=data;
    this.choose(this.site?.id,this.endpoint);return true;
   }catch{if(request===this.request)this.notice("Room settings unavailable. Check the companion integration.",true)}
 }
 choose(site,endpoint){
   this.site=this.data.sites.find(s=>s.id===site)||this.data.sites[0];
   const mapped=this.site?.phones.filter(p=>p.mapped)||[];
   this.endpoint=mapped.find(p=>p.id===endpoint)?.id||mapped[0]?.id;
   this.draft=structuredClone(this.site?.rooms[this.endpoint]||initial());
   delete this.draft.user_id;
   this.undoStack=[];this.redoStack=[];this.dirty=false;this.draw();
 }
 notice(text,error=false){if(this.status){this.status.textContent=text;this.status.className=error?"warn":""}}
 async save(remove=false){
   const problems=this.check();
   if(!remove&&problems.length){this.notice(problems.join(" "),true);return}
   if(!confirm(remove?"Remove this room and its actions?":"Apply these devices and actions to extension "+this.phone.number+"? Incoming calls will offer room answering."))return;
   const endpoint=this.endpoint;
   const card=this.shadowRoot.querySelector("ha-card");
   this.notice(remove?"Removing room…":"Saving room…");
   card.inert=true;
   try{
     await rpc(this.h,remove?"remove":"save",{site_id:this.site.id,endpoint,draft:this.draft});
     if(await this.load())this.notice(remove?"Room removed.":"Room saved for extension "+(this.phone?.number||"")+".");
     else if(card.isConnected)this.notice("Saved. Refresh to reload the room settings.",true);
   }catch{if(card.isConnected)this.notice("Could not save. Refresh the devices and check for another edit.",true)}
   finally{card.inert=false}
 }
 get phone(){return this.site?.phones.find(p=>p.id===this.endpoint)}
 check(){
   const d=this.draft,issues=[];
   if(!this.phone)issues.push("Assign a Home Assistant user to this extension first.");
   if(d.camera&&!this.phone?.video)issues.push("Enable video on the extension.");
   if(d.microphone==="camera"&&!d.camera)issues.push("Choose a camera with audio.");
   if([d.microphone,d.speaker].includes("sip")&&!this.site.phones.some(p=>p.id===d.phone&&p.id!==this.endpoint))issues.push("Select a different SIP phone.");
   if(d.microphone==="sip"&&d.speaker==="sip"&&d.output_phone&&!this.site.phones.some(p=>p.id===d.output_phone&&p.id!==this.endpoint))issues.push("Select an available speaker phone.");
   if(d.speaker==="display"&&!d.display)issues.push("Choose a TV.");
   if(d.display&&(!d.viewer||!d.view||!d.dashboard||!this.h.services?.cast?.show_lovelace_view))issues.push("Select a viewer, Cast service and dashboard view.");
   for(const [phase,steps] of Object.entries(d.actions)){
     if(steps.at(-1)?.startsWith("wait."))issues.push("Add an action after the last wait on "+phase+".");
     const waits=steps.filter(k=>k.startsWith("wait.")).reduce((s,k)=>s+Number(k.slice(5)),0);
     if(waits>30)issues.push("Limit waits on "+phase+" to 30 seconds total.");
     for(const k of steps)if(k.startsWith("route.")&&!this.site.automations?.includes(k.slice(6)))issues.push("Reconnect the "+k.slice(6)+" route.");
   }
   for(const id of [d.display,d.camera,...Object.values(d.actions).flat().filter(k=>!k.startsWith("wait.")&&!k.startsWith("route."))])if(id&&!(id.startsWith("rest_command.")&&this.h.services?.rest_command?.[id.split(".")[1]])&&(!this.h.states[id]||this.h.states[id].state==="unavailable"))issues.push(id+" is unavailable.");
   return issues;
 }
 checkpoint(){
   this.undoStack.push(structuredClone(this.draft));
   if(this.undoStack.length>40)this.undoStack.shift();
   this.redoStack=[];
 }
 restore(from,to){
   if(!from.length)return;
   to.push(this.draft);this.draft=from.pop();this.dirty=true;this.draw();
 }
 change(key,value){this.checkpoint();this.draft[key]=value;this.dirty=true;this.draw()}
 draw(){
   const root=this.shadowRoot,scroll=root.querySelector(".map");
   root.replaceChildren();el(root,"style",styles);
   const c=el(root,"ha-card");c.style.containerType="inline-size";
   const top=el(c,"header");el(top,"b","Room studio");
   if(!this.h?.user?.is_admin){el(c,"footer","Home Assistant administrator access required.");return}
   button(top,"Refresh",()=>{if(!this.dirty||confirm("Discard unsaved changes?"))void this.load()});
   button(top,this.hasAttribute("expanded")?"Exit full screen":"Full screen",()=>{this.toggleAttribute("expanded");this.draw()});
   this.onkeydown=e=>{if(e.key==="Escape"){this.removeAttribute("expanded");this.draw()}};
   if(!this.data||!this.site){this.status=el(c,"footer",this.data?"Connect a Simson location first.":"Loading rooms…");return}
   const tools=el(c,"div","","tools");
   const mayLeave=()=>!this.dirty||confirm("Discard unsaved changes?");
   select(tools,"Location",this.data.sites.map(s=>[s.id,s.name]),this.site.id,v=>mayLeave()?this.choose(v):this.draw());
   select(tools,"When this line rings",this.site.phones.filter(p=>p.mapped).map(p=>[p.id,p.number+" · "+p.name]),this.endpoint,v=>mayLeave()?this.choose(this.site.id,v):this.draw());
   for(const [name,z] of [["−",-.15],["+",.15]])button(tools,name,()=>{this.zoom=Math.min(1.6,Math.max(.48,this.zoom+z));this.draw()}).setAttribute("aria-label",z>0?"Zoom in":"Zoom out");
   button(tools,"Undo",()=>this.restore(this.undoStack,this.redoStack)).disabled=!this.undoStack.length;
   button(tools,"Redo",()=>this.restore(this.redoStack,this.undoStack)).disabled=!this.redoStack.length;
   button(tools,"Arrange",()=>this.change("layout",{}));
   if(!this.phone){el(c,"footer","Map an extension under Integrations → Home Assistant → Call notifications, then refresh.");return}
   const d=this.draft;
   const split=el(c,"div","","split"),map=el(split,"div","","map"),world=el(map,"div","","world");
   world.style.zoom=this.zoom;
   const ns="http://www.w3.org/2000/svg",svg=document.createElementNS(ns,"svg");
   world.append(svg);
   const nodes={},xy=k=>d.layout[k]||points[k];
   const paint=()=>{
    const w=Math.max(690,...Object.keys(title).map(k=>xy(k)[0]+190)),h=Math.max(415,...Object.keys(title).map(k=>xy(k)[1]+100));
    world.style.width=w+"px";world.style.height=h+"px";svg.setAttribute("width",w);svg.setAttribute("height",h);
    svg.replaceChildren();
    for(const [k,b] of Object.entries(nodes)){
      const [x,y]=xy(k);b.style.left=x+"px";b.style.top=y+"px";
      if(k==="input")continue;
      const [a,t]=xy("input"),path=document.createElementNS(ns,"path");
      const bend=(a+166+x)/2;
      path.setAttribute("d",`M${a+166} ${t+38} C${bend} ${t+38} ${bend} ${y+38} ${x} ${y+38}`);
      path.setAttribute("stroke",k===this.selected?"var(--accent)":"var(--secondary-text-color)");
      path.setAttribute("stroke-width",k===this.selected?"3":"1.5");path.setAttribute("fill","none");
      path.style.cursor="pointer";path.style.pointerEvents="stroke";
      path.onclick=()=>{this.selected=k;this.draw()};svg.append(path);
    }
   };
   const audioLabel=(role,id)=>role==="sip"?(this.site.phones.find(p=>p.id===id)?.number||"Choose a phone"):role==="browser"?"This device":role==="camera"?"Camera mic":"TV audio";
   const detail={input:this.phone.number,camera:d.camera||"Receive only",microphone:audioLabel(d.microphone,d.phone),speaker:audioLabel(d.speaker,d.microphone==="sip"&&d.output_phone||d.phone),display:d.display||"This screen",events:Object.values(d.actions).flat().length+" configured"};
   for(const [k,label] of Object.entries(title)){
    const b=nodes[k]=button(world,"",()=>{this.selected=k;this.draw()},"node");
    b.setAttribute("aria-pressed",k===this.selected);
    el(b,"span",["camera","microphone"].includes(k)?"↑ Send":["display","speaker"].includes(k)?"↓ Receive":k==="input"?"Trigger":"Lifecycle");
    el(b,"b",label);el(b,"small",detail[k]);
    b.onpointerdown=e=>{
      const [x,y]=xy(k);b.setPointerCapture(e.pointerId);let dragged=false;
      b.onpointermove=m=>{
        if(Math.abs(m.clientX-e.clientX)+Math.abs(m.clientY-e.clientY)<4)return;
        if(!dragged){this.checkpoint();dragged=true}
        d.layout[k]=[x+(m.clientX-e.clientX)/this.zoom,y+(m.clientY-e.clientY)/this.zoom].map(n=>Math.max(0,Math.min(1600,Math.round(n))));
        this.dirty=true;paint()
      };
      b.onlostpointercapture=()=>{b.onpointermove=null;if(dragged){this.selected=k;this.draw()}};
    };
   }
   paint();if(scroll){map.scrollTop=scroll.scrollTop;map.scrollLeft=scroll.scrollLeft}
   const panel=el(split,"aside");el(panel,"h3",title[this.selected]);
   const entities=(...domains)=>Object.values(this.h.states).filter(s=>domains.includes(s.entity_id.split(".")[0])).map(s=>[s.entity_id,s.attributes.friendly_name||s.entity_id]);
   const field=(k,label,options)=>select(panel,label,options,d[k],v=>this.change(k,v));
   switch(this.selected){
    case "input":el(panel,"p","Select a card or connector to edit it. Drag cards to rearrange. On a call, choose Answer in room to share the selected devices.");break;
    case "camera":field("camera","Send to caller",[["","Receive only"],...entities("camera")]);el(panel,"small","Add RTSP cameras to Home Assistant first. A WebRTC camera stream is required.");break;
    case "microphone":field("microphone","Send audio from",[["browser","This device"],["sip","SIP phone"],["camera","Camera microphone"]]);break;
    case "speaker":field("speaker","Play caller on",[["browser","This device"],["sip","SIP phone"],["display","TV speakers"]]);break;
    case "display":
      field("display","Cast to",[["","This screen"],...entities("media_player")]);
      if(d.display){
        field("viewer","Screen account",[["","Choose user"],...this.data.users.map(u=>[u.id,u.name])]);
        for(const k of ["dashboard","view"]){const i=el(el(panel,"label",k==="view"?"View path":"Dashboard path"),"input");i.value=d[k];i.onchange=()=>this.change(k,i.value.trim())}
        el(panel,"small","Put this card on the target view. Choose the account that the display uses.");
        const code=el(panel,"pre","type: custom:simson-room-screen\nsite_id: "+this.site.id+"\nendpoint: "+this.endpoint);
        code.style.cssText="white-space:pre-wrap;overflow-wrap:anywhere;user-select:all";
      }break;
    case "events":{
      const tabs=el(panel,"div","","steps");
      for(const phase of phases){
        const count=d.actions[phase]?.length||0;
        const tab=button(tabs,phase[0].toUpperCase()+phase.slice(1)+(count?" · "+count:""),()=>{this.phase=phase;this.draw()});
        tab.setAttribute("aria-pressed",this.phase===phase);
      }
      const list=d.actions[this.phase]||[];
      const save=next=>this.change("actions",{...d.actions,[this.phase]:next});
      const move=(index,offset)=>{
        const next=list.slice();
        next.splice(index+offset,0,...next.splice(index,1));save(next);
      };
      const actions=[
        ...(this.site.automations||[]).map(k=>["route."+k,"Simson route · "+k]),
        ...entities("script","automation").map(([k,name])=>[k,(k.startsWith("script.")?"Script":"Automation")+" · "+name]),
        ...Object.keys(this.h.services?.rest_command||{}).map(k=>["rest_command."+k,"Webhook · "+k]),
        ...[1,2,3,5,10,15,20,30].map(n=>["wait."+n,"Wait "+n+" s"])
      ];
      const labels=new Map(actions);
      const sequence=el(panel,"ol","","sequence");
      if(!list.length)el(panel,"small","No actions on this event yet.");
      list.forEach((step,i)=>{
        const item=el(sequence,"li");
        el(item,"b",labels.get(step)||"Unavailable · "+step);
        const controls=el(item,"div");
        button(controls,"↑ Up",()=>move(i,-1)).disabled=i===0;
        button(controls,"↓ Down",()=>move(i,1)).disabled=i===list.length-1;
        button(controls,"Remove",()=>save(list.filter((_,j)=>i!==j)));
      });
      if(list.length<6)select(panel,"Add a step · "+list.length+" of 6",[["","Choose action or wait"],...actions.filter(([k])=>k.startsWith("wait.")||!list.includes(k))],"",v=>{if(v)save([...list,v])});
      el(panel,"small","Steps start in order. A change in call state cancels the remaining steps. Each Simson route can run once per minute in this location.");
      if(!this.site.automations?.length)el(panel,"small","Connect a scoped automation key to list a Simson route here. Home Assistant REST commands appear here as webhooks.");
    }
   }
   if(["speaker","microphone"].includes(this.selected)&&[d.speaker,d.microphone].includes("sip")){
    const phones=this.site.phones.filter(p=>p.id!==this.endpoint).map(p=>[p.id,p.number+" · "+p.name]);
    const split=d.microphone==="sip"&&d.speaker==="sip";
    field("phone",split?"Microphone phone":"Room audio phone",[["","Select extension"],...phones]);
    if(split)field("output_phone","Speaker phone",[["","Same as microphone"],...phones.filter(([id])=>id!==d.phone)]);
    el(panel,"small","Each distinct phone must answer a room call. Hanging up any room phone ends the call.");
   }
   const footer=el(c,"footer");this.status=el(footer,"div");this.status.setAttribute("role","status");
   if(d.revision)button(footer,"Remove",()=>this.save(true));
   button(footer,"Check setup",()=>{const issues=this.check();this.notice(issues.join(" ")||"Configuration valid. Test media on a call.",!!issues.length)});
   button(footer,"Save room",()=>this.save(),"primary").disabled=!this.dirty&&!!d.revision;
   const issues=this.check();this.notice(issues.join(" ")||(this.dirty?"Unsaved changes":d.revision?"Saved · Revision "+d.revision:"New room"),!!issues.length);
 }
}

class RoomScreen extends HTMLElement{
 constructor(){
  super();const root=this.attachShadow({mode:"open"});el(root,"style",styles);
  this.video=el(root,"video");this.video.autoplay=true;this.video.playsInline=true;
  this.status=el(root,"footer","Waiting for room video");
  this.play=button(root,"Play call",()=>void this.video.play().then(()=>this.play.hidden=true));this.play.hidden=true;
 }
 setConfig(c){if(!c.site_id||!c.endpoint)throw new Error("Copy this screen’s configuration from Room studio.");this.reset();this.config={site_id:c.site_id,endpoint:c.endpoint};this.start()}
 set hass(h){if(this.h?.connection!==h.connection||this.h?.user?.id!==h.user?.id){this.h=h;this.reset();this.start()}}
 connectedCallback(){this.start()}
 disconnectedCallback(){this.reset()}
 reset(){this.seq=Symbol();clearTimeout(this.timer);this.timer=null;this.peer?.close();this.peer=null;this.video.srcObject=null;this.play.hidden=true}
 start(){if(this.h&&this.config&&this.isConnected&&!this.timer){this.timer=-1;void this.poll(this.seq)}}
 async poll(seq){
   if(seq!==this.seq||!this.isConnected)return;
   try{
    const payload={...this.config,generation:crypto.randomUUID()};
    const data=await rpc(this.h,"poll",payload);
    if(seq!==this.seq)return;
    if(!data.offer){
      this.peer?.close();this.peer=null;this.video.srcObject=null;this.play.hidden=true;this.status.textContent="Waiting for room video";
    }else if(!this.peer||this.active!==data.generation){
      this.peer?.close();
      const peer=this.peer=new RTCPeerConnection(),stream=new MediaStream();
      this.active=data.generation;
      peer.ontrack=e=>{
        if(this.peer!==peer)return;
        stream.addTrack(e.track);this.video.srcObject=stream;
        this.video.play().catch(()=>{if(this.peer===peer)this.play.hidden=false});
        this.status.textContent="Room call";
      };
      await peer.setRemoteDescription({type:"offer",sdp:data.offer});
      await peer.setLocalDescription(await peer.createAnswer());
      for(let i=0;i<25&&peer.iceGatheringState!=="complete";i++)await new Promise(r=>setTimeout(r,80));
      if(seq!==this.seq)return;
      await rpc(this.h,"answer",{...payload,generation:data.generation,sdp:peer.localDescription.sdp});
    }
   }catch{
    if(seq!==this.seq)return;
    this.peer?.close();this.peer=null;this.video.srcObject=null;
    this.status.textContent="Waiting for the authorized room connection.";
   }
   if(seq===this.seq)this.timer=setTimeout(()=>this.poll(seq),this.peer?3000:1800);
 }
}
for(const [type,name,C] of [["simson-room-studio","Simson room studio",RoomStudio],["simson-room-screen","Simson room screen",RoomScreen]]){
 if(!customElements.get(type))customElements.define(type,C);
 window.customCards??=[];
 if(!window.customCards.some(card=>card.type===type))window.customCards.push({type,name,description:type.endsWith("studio")?"Route camera, audio and screen devices for a call.":"Use the configuration from Room studio.",preview:false});
}
