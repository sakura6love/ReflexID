import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
const source = readFileSync(new URL("../backend/product/static/js/camera.js", import.meta.url));
const { GuidanceCamera, followText } = await import("data:text/javascript;base64,"+source.toString("base64"));
const frame = offset => {
  const pixels = new Float32Array(256*192).fill(140);
  for(let row=80;row<104;row++) for(let col=64;col<192;col++) {
    pixels[row*256+col+offset] = (row*47+col*row)%241;
  }
  return pixels;
};
const box = [.25,80/192,.75,104/192];
const moved = followText(frame(0),frame(8),256,192,box);
assert.equal(moved[0],.25+8/256);
assert.equal(followText(frame(0),new Float32Array(256*192),256,192,box),null);
const camera = Object.create(GuidanceCamera.prototype);
Object.assign(camera,{firstFrameReady:true,video:{videoWidth:256,videoHeight:192,clientWidth:256,clientHeight:192},mode:"single",item_hint:"body_sn",target:{box,best:{char_h:.04,ocr_score:.93}},metrics:{brightness:130,glare:0,motion:0,sharpness:150}});
for(const [change,expected] of [[{},"ready"],[{motion:42},"moving"],[{brightness:28},"dark"],[{sharpness:18},"blur"],[{sharpness:22,glare:.2},"glare"]]){
  const original = camera.metrics;
  camera.metrics={...original,...change};
  assert.equal(camera.resolveHint().code,expected);
  camera.metrics=original;
}
camera.target.box=[.03,.4,.96,.53];
assert.equal(camera.resolveHint().code,"near");
camera.target.box=[.39,.45,.61,.47];
camera.target.best.char_h=.02;
assert.equal(camera.resolveHint().code,"far");
camera.video.clientWidth=128;
assert.ok(Math.abs(camera.previewBox()[0]-.28)<.001);
console.log("tracking, loss, focus, motion, glare, dark, distance and cover passed");
