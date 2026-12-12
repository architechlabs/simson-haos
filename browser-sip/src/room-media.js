import {Inviter,SessionState,UserAgent} from "sip.js";

const wait=ms=>new Promise(done=>setTimeout(done,ms));
const uuid=()=>crypto.randomUUID();
const track=(stream,kind)=>stream?.getTracks().find(t=>t.kind===kind && t.readyState==="live");
const rpc=(room,op,data={})=>room.hass.callWS({type:"simson_v2/rooms",site_id:room.site,endpoint:room.endpoint,op,generation:room.generation,...data});
async function description(peer,offer){
  await peer.setLocalDescription(offer);
  for(let i=0;i<25 && peer.iceGatheringState!=="complete";i++) await wait(80);
  return peer.localDescription.sdp;
}

export class RoomMedia {
  constructor(hass,site,settings,report){
    Object.assign(this,settings,{hass,site,report,generation:uuid(),closed:false,owned:[],peers:[],outputs:[],legs:[],timers:[]});
  }
  assertOpen(){if(this.closed) throw new Error("Room ended")}
  peer(){
    this.assertOpen();
    const peer=new RTCPeerConnection();
    this.peers.push(peer);
    return peer;
  }
  async cameraSource(audio,video){
    const peer=this.peer();
    for(const kind of [...(audio?["audio"]:[]),...(video?["video"]:[])])peer.addTransceiver(kind,{direction:"recvonly"});
    const offer=await description(peer,await peer.createOffer());
    this.assertOpen();
    const candidates=[];
    let failed=false;
    const stop=await this.hass.connection.subscribeMessage(async msg=>{
      if(this.closed)return;
      try{
        if(msg.error||msg.code)failed=true;
        if(msg.answer){
          await peer.setRemoteDescription({type:"answer",sdp:msg.answer});
          for(const candidate of candidates)await peer.addIceCandidate(candidate);
        }
        if(msg.candidate){
          if(peer.remoteDescription)await peer.addIceCandidate(msg.candidate);
          else candidates.push(msg.candidate);
        }
      }catch{failed=true}
    },{type:"camera/webrtc/offer",entity_id:this.camera,offer});
    if(this.closed){await stop();this.assertOpen()}
    this.unsubscribe=stop;
    for(let i=0;i<80&&!failed;i++){
      this.assertOpen();
      const stream=new MediaStream(peer.getReceivers().map(r=>r.track).filter(t=>!t.muted));
      if((!audio||track(stream,"audio"))&&(!video||track(stream,"video")))return stream;
      await wait(100);
    }
    throw new Error("No live camera track");
  }
  async prepare(video){
    const tracks=[];
    if(this.microphone==="browser"){
      const mic=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true},video:false});
      if(this.closed){mic.getTracks().forEach(t=>t.stop());this.assertOpen()}
      tracks.push(...mic.getAudioTracks());
      this.owned.push(...tracks);
    }else if(this.microphone==="sip"){
      this.context=new AudioContext();
      this.silent=this.context.createMediaStreamDestination();
      tracks.push(...this.silent.stream.getTracks());
      this.owned.push(...tracks);
    }
    if(this.camera&&(video||this.microphone==="camera")){
      const source=await this.cameraSource(this.microphone==="camera",video);
      tracks.push(...source.getTracks());
    }
    this.assertOpen();
    this.stream=new MediaStream(tracks);
    return this.stream;
  }
  setSpeaker(enabled){
    this.outputs.forEach(t=>{t.enabled=enabled});
    this.muted=!enabled;
  }
  async connect(phone,call){
    this.assertOpen();
    const handler=call.session.sessionDescriptionHandler;
    const remote=handler.remoteMediaStream;
    if(this.display){
      this.displayCall(remote).catch(()=>{
        this.displayPeer?.close();
        if(!this.closed){
          rpc(this,"stop").catch(()=>{});
          this.report("Display unavailable. Check Cast, viewer access and the TV dashboard.");
        }
      });
    }
    if(this.microphone!=="sip"&&this.speaker!=="sip")return;
    const mic=this.microphone==="sip"?this.number:null;
    const speaker=this.speaker==="sip"?(this.output_number||this.number):null;
    const numbers=[...new Set([mic,speaker].filter(Boolean))];
    if(!this.number||numbers.some(n=>!/^\d{2,8}$/.test(n)||n===call.peer||n===phone.config.extension))throw new Error("Invalid audio loop");
    await Promise.all(numbers.map(n=>this.connectPhone(phone,call,n,n===mic,n===speaker)));
  }
  async connectPhone(phone,call,number,useMic,useSpeaker){
    this.assertOpen();
    const handler=call.session.sessionDescriptionHandler;
    const remote=handler.remoteMediaStream;
    const target=UserAgent.makeURI("sip:"+number+"@"+phone.config.registrationRealm);
    const leg=new Inviter(phone.ua,target,{sessionDescriptionHandlerOptions:{constraints:{audio:true,video:false}}});
    this.legs.push(leg);
    const incoming=track(remote,"audio");
    if(!incoming)throw new Error("Missing call audio");
    // A microphone-only leg must never carry the remote caller's audio.
    const toPhone=useSpeaker?incoming.clone():this.silent.stream.getAudioTracks()[0].clone();
    this.owned.push(toPhone);
    toPhone.enabled=useSpeaker&&!this.muted;
    if(useSpeaker)this.outputs.push(toPhone);
    phone.roomSources.set(leg,new MediaStream([toPhone]));
    leg.stateChange.addListener(async state=>{
      if(this.closed)return;
      if(state===SessionState.Terminated){void phone.end("The room phone disconnected.");return}
      if(state!==SessionState.Established||!useMic)return;
      try{
        const fromPhone=track(leg.sessionDescriptionHandler.remoteMediaStream,"audio").clone();
        this.owned.push(fromPhone);
        fromPhone.enabled=!call.muted;
        this.input=fromPhone;
        await handler.peerConnection.getSenders().find(s=>s.track?.kind==="audio").replaceTrack(fromPhone);
      }catch{if(!this.closed)void phone.end("Could not connect the room microphone.")}
    });
    await leg.invite();
    if(this.closed)return;
    this.timers.push(setTimeout(()=>{if(!this.closed&&leg.state!==SessionState.Established)void phone.end("Room phone "+number+" did not answer.")},25000));
  }
  async displayCall(remote){
    const peer=this.displayPeer=this.peer();
    for(const t of remote.getTracks()){
      if(t.kind==="audio"&&this.speaker!=="display")continue;
      const output=t.clone();
      this.owned.push(output);
      if(t.kind==="audio"){output.enabled=!this.muted;this.outputs.push(output)}
      peer.addTrack(output);
    }
    if(!peer.getSenders().length)return;
    const sdp=await description(peer,await peer.createOffer());
    this.assertOpen();
    await rpc(this,"offer",{sdp});
    this.assertOpen();
    await this.hass.callService("cast","show_lovelace_view",{entity_id:this.display,dashboard_path:this.dashboard,view_path:this.view});
    const deadline=Date.now()+25000;
    while(!this.closed){
      const {answer}=await rpc(this,"check");
      if(this.closed)return;
      if(answer&&!peer.remoteDescription)await peer.setRemoteDescription({type:"answer",sdp:answer});
      if(peer.connectionState==="failed"||peer.connectionState!=="connected"&&Date.now()>deadline)throw new Error("No display");
      await wait(answer?4000:600);
    }
  }
  close(){
    if(this.closed)return;
    this.closed=true;
    this.timers.forEach(timer=>clearTimeout(timer));
    this.owned.forEach(t=>t.stop());
    this.peers.forEach(p=>p.close());
    this.context?.close().catch(()=>{});
    if(this.unsubscribe)Promise.resolve(this.unsubscribe()).catch(()=>{});
    if(this.display)rpc(this,"stop").catch(()=>{});
    for(const leg of this.legs)void leg.dispose().catch(()=>{});
  }
}
