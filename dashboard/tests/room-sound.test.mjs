import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import vm from 'node:vm';
import ts from 'typescript';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';

const require = createRequire(import.meta.url);
const source = readFileSync(new URL('../app/room-sound.tsx', import.meta.url), 'utf8');
const code = ts.transpileModule(source, { compilerOptions: {
  module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2020,
} }).outputText;
const data = new Map();
test.beforeEach(() => data.clear());
const context = { exports: {}, require, URL, localStorage: { getItem: key => data.get(key) || null } };
vm.runInNewContext(code, context);
const { roomSoundKey, readRoomSound, RoomSoundSettings } = context.exports;

test('room identity matches event URLs, strips query but isolates platforms', () => {
  assert.equal(roomSoundKey('bili_live', '123456'), roomSoundKey('bili_live', 'https://live.bilibili.com/123456?from=notice'));
  assert.equal(roomSoundKey('douyin_live', 'https://live.douyin.com/123/'), roomSoundKey('douyin_live', 'https://live.douyin.com/123?from=notice'));
  assert.notEqual(roomSoundKey('bili_live', '123'), roomSoundKey('douyin_live', '123'));
  assert.equal(roomSoundKey('bili_live', ' '), '');
});

test('per-room mute is opt-out and does not silence other rooms', () => {
  data.set('monitor-room-sound:bili_live:123456', JSON.stringify({ enabled: false, fileName: 'room.mp3' }));
  assert.equal(readRoomSound('bili_live:123456').enabled, false);
  assert.equal(readRoomSound('bili_live:123456').fileName, 'room.mp3');
  assert.equal(readRoomSound('bili_live:910008').enabled, true);
  data.set('monitor-room-sound:invalid', '{broken');
  assert.equal(readRoomSound('invalid').enabled, true);
});

test('server markup never depends on browser-local mute or file names', () => {
  const render = () => renderToStaticMarkup(React.createElement(RoomSoundSettings, { soundKey: 'bili_live:123' }));
  const initial = render();
  data.set('monitor-room-sound:bili_live:123', JSON.stringify({ enabled: false, fileName: 'test.ogg' }));
  assert.equal(readRoomSound('bili_live:123').enabled, false);
  assert.equal(render(), initial);
});

test('settings keep notification semantics and audio picker within existing forms', () => {
  const html = renderToStaticMarkup(React.createElement(RoomSoundSettings, { soundKey: 'bili_live:123456' }));
  assert.match(html, /直播通知播放音乐/);
  assert.match(html, /关闭音乐仍会正常通知/);
  assert.match(html, /type="file"/);
  assert.doesNotMatch(html, /<form/); // Never nest forms inside the target editor.
});
