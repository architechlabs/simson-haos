"""Exercise the room designer and two real WebRTC hops without any SIP network."""
from functools import partial
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from subprocess import check_output,DEVNULL,PIPE
import threading
from playwright.sync_api import sync_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
WWW=ROOT.parent/"custom_components"/"simson"/"www"

def test_camera_display_and_editor():
    source=check_output(["node","--input-type=module","-e",
       "import {build} from 'esbuild';const result=await build({entryPoints:['src/room-media.js'],format:'iife',globalName:'MediaTest',bundle:true,write:false});process.stdout.write(result.outputFiles[0].text)"],cwd=ROOT,stdin=DEVNULL,stderr=PIPE,timeout=20).decode()
    with ThreadingHTTPServer(("127.0.0.1",0),partial(SimpleHTTPRequestHandler,directory=str(WWW))) as server, sync_playwright() as playwright:
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            browser=playwright.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page=browser.new_page()
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.add_script_tag(content=source)
            page.add_script_tag(url="/room-cards.js")
            page.evaluate("""() => {
              document.body.replaceChildren();
              window.confirm=()=>true;
              const settings={id:"site",name:"Test",rooms:{},phones:[{name:"Desk",number:"203",id:"line",mapped:true,video:true}]};
              window.ha={user:{id:"operator",is_admin:true},states:{"camera.door":{attributes:{},entity_id:"camera.door",state:"on"}},
              connection:{},callWS:async msg=>{
                if(msg.op==="list")return {sites:[settings],users:[]};
                if(msg.op==="save"){settings.rooms.line={...msg.draft,revision:1};window.saved=msg.draft;return {}}
                throw Error("unexpected op")
              }};
              const studio=document.createElement("simson-room-studio");studio.hass=ha;document.body.append(studio);
            }""")
            page.get_by_role("button",name="Full screen").click()
            page.get_by_role("button",name="↑ Send Video source",exact=False).click()
            page.get_by_label("Send to caller").select_option("camera.door")
            page.get_by_role("button",name="Save room").click()
            expect(page.get_by_text("Room saved for extension 203.",exact=True)).to_be_visible()
            assert page.evaluate("saved.camera")=="camera.door"
            page.evaluate("""async () => {
              const canvas=document.createElement("canvas");canvas.width=320;canvas.height=240;
              let tick=0;setInterval(()=>{const c=canvas.getContext("2d");c.fillStyle=tick++%2?"red":"green";c.fillRect(0,0,320,240)},70);
              const video=canvas.captureStream(15),audio=new AudioContext(),dest=audio.createMediaStreamDestination(),tone=audio.createOscillator();
              tone.connect(dest);tone.start();video.addTrack(dest.stream.getAudioTracks()[0]);
              let signal={},cam=new RTCPeerConnection();
              ha.connection.subscribeMessage=async (cb,msg)=>{
                await cam.setRemoteDescription({type:"offer",sdp:msg.offer});
                video.getTracks().forEach(track=>cam.addTrack(track,video));
                await cam.setLocalDescription(await cam.createAnswer());
                while(cam.iceGatheringState!=="complete")await new Promise(done=>setTimeout(done,50));
                cb({answer:cam.localDescription.sdp});return ()=>cam.close();
              };
              ha.callWS=async msg=>{
                if(msg.op==="offer")signal={offer:msg.sdp,generation:msg.generation};
                if(msg.op==="answer")signal.answer=msg.sdp;
                if(msg.op==="stop")signal={};
                return signal;
              };
              ha.callService=async (domain,service)=>{
                if(domain!=="cast"||service!=="show_lovelace_view")throw Error("unexpected service");
                const screen=document.createElement("simson-room-screen");
                screen.setConfig({site_id:"site",endpoint:"line"});screen.hass=ha;document.body.append(screen);
              };
              window.room=new MediaTest.RoomMedia(ha,"site",{camera:"camera.door",microphone:"camera",speaker:"display",endpoint:"line",display:"media_player.test"},()=>{});
              const source=await room.prepare(true);
              if(source.getTracks().length!==2)throw Error("camera streams missing");
              window.cast=room.displayCall(source);
            }""")
            page.wait_for_function("""()=>document.querySelector("simson-room-screen")?.shadowRoot.querySelector("video").currentTime>0.35""",timeout=15000)
            assert page.evaluate("""()=>{const v=document.querySelector("simson-room-screen").shadowRoot.querySelector("video");return v.videoWidth===320 && v.srcObject.getAudioTracks().length===1}""")
            assert page.evaluate("""()=>{room.close();return room.peers.every(p=>p.connectionState==="closed")&&room.owned.every(t=>t.readyState==="ended")}""")
            browser.close()
        finally:
            server.shutdown()
