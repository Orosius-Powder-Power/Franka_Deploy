"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const app = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

// Exercise the deployed event handlers without microphone, model or robot access.
function page(original = "", language = "zh-CN") {
  const elements = {};
  const get = id => elements[id] ??= {addEventListener() {}};
  const field = get("instruction"), button = get("dictate");
  field.value = original;
  field.maxLength = 2000;
  get("speech-language").value = language;
  let active;
  class Speech {
    start() { active = this; this.onstart(); }
    stop() { this.stopped = true; }
    result(text, isFinal = false) {
      this.onresult({resultIndex:0, results:[Object.assign([{transcript:text}], {isFinal})]});
    }
  }
  const context = vm.createContext({
    window:{webkitSpeechRecognition:Speech, addEventListener() {}},
    document:{getElementById:get, querySelectorAll:() => [],
      querySelector:() => ({classList:{contains:() => true}})},
    AbortController, setTimeout() {}, clearTimeout() {}, fetch:() => new Promise(() => {})
  });
  get("task").elements = {mode:{value:"preview"}};
  vm.runInContext(app, context);
  vm.runInContext(`snapshot={phase:"idle"}; connected=true;
    models=[{provider:"test",id:"mono",compatible:true}];
    $("model").value=modelKey(models[0]); controls();`, context);
  return {field, get, click() { button.onclick(); return active; }};
}

test("中文逐字回调、改词和重复终稿只写入一次", () => {
  const {field, get, click} = page();
  const r = click();
  assert.equal(get("start").disabled, true);
  for (const text of ["请","请一","请一次","请一次执","请一次执行","请一次执行以下任务"]) {
    r.result(text);
    assert.equal(field.value, "");
    assert.equal(get("speech-status").textContent, "识别中 · " + text);
  }
  r.result("请依次执行以下任务", true);
  r.result("请依次执行以下任务", true);
  assert.equal(field.value, "");
  r.onend();
  r.onend();
  assert.equal(field.value, "请依次执行以下任务");
  assert.equal(get("start").disabled, false);
});

test("手动结束后接收迟到的终稿，忽略上次录音回调", () => {
  const {field, click} = page("请");
  const first = click();
  first.result("向左", true);
  first.result("向左一点", true);
  click();
  assert.ok(first.stopped);
  first.result("向左一点点", true);
  first.onend();
  const second = click();
  first.result("旧指令", true);
  first.onend();
  second.result("，再等等", true);
  second.onend();
  assert.equal(field.value, "请向左一点点，再等等");
});

test("英文保留原文字和句中真实重复", () => {
  const {field, click} = page("Move", "en-US");
  const r = click();
  r.result("very very slowly", true);
  r.onend();
  assert.equal(field.value, "Move very very slowly");
});

test("无终稿、识别失败、手动改写和超长输入不覆盖已有指令", () => {
  const {field, click, get} = page("原文");
  let r = click();
  r.result("半句话");
  r.onend();
  assert.equal(field.value, "原文");
  r = click();
  r.result("不可靠的结果", true);
  r.onerror({error:"network"});
  r.onend();
  assert.match(get("speech-status").textContent, /network/);
  assert.equal(field.value, "原文");
  r = click();
  field.value = "手动修改";
  r.result("另一段", true);
  r.onend();
  assert.equal(field.value, "手动修改");
  r = click();
  r.result("字".repeat(2000), true);
  r.onend();
  assert.equal(field.value, "手动修改");
});
