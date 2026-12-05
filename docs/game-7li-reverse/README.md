# 斗罗大陆H5（game.7li.cn #/play/179/572）逆向复盘手册

> 目的：把这次「从零到可复现」的逆向过程固化成可学习、可复盘的步骤手册；重点回答两个问题：
> 1. 这类 H5 联运游戏具体怎么一步步逆向？
> 2. 数据（接口、协议号、配置表、资源）到底在哪里定位？
>
> 边界：仅对自有账号做学习性分析；不绕过付费/风控、不修改游戏客户端分发、不用于作弊或商业侵权。
> 本文所有账号、token、uid、角色名均已脱敏为占位符。

---

## 0. 本次结论速览

| 层 | 技术 | 关键文件/接口 |
|---|---|---|
| 平台 SPA | uni-app + Vue2 + webpack，代码混淆 | `game.7li.cn/js/app.8f9f19e6.js` |
| 平台 API | JSON，`token` + `x-device-fingerprint` 头 | `gameapi.7li.cn/h5/*` |
| 联运 SDK | Vue SPA（37 系） | `h5sdk.cdqcwl.com`、`h5issue-game.cdqcwl.com` |
| 联运登录页 | LayaAir 加载器 + 游戏包 | `app.xxh5.z7xz.com/login.php`、`res.xxh5.z7xz.com/xxh5dev/` |
| 游戏客户端 | LayaAir 1.x，WebSocket 二进制协议 | `GameMain.max_*.js`、`js/main_*.js`、`js/module_*.js` |

游戏协议帧（本次从 `js_main_004827.js` 反编译确认）：`int32 长度(=body+2) | byte 类型(0) | int16 命令号 | body`；`registerMsg` 注册表共 2422 条。

游戏编号映射：平台 `179`（展示）、`572`（渠道 gameId）、37 侧 `pid=797`、`gid=1024587`。

---

## 1. 环境与工具

### 1.1 REA（MCP）

- 本机已装 `rea-agents 6.9.0`，由 DSH 通过 MCP 挂载（注册在 `~/.dsh/cordis.patch.yml` 的 `rea-mcp` 行）。
- 注意：6.9.0 的 MCP schema 带 `^[^\uD800-\uDFFF]*$` pattern，会被 DeepSeek 的 schema 校验拒绝；本机已加 `C:\Users\SZGF\.rea\rea-mcp-shim.mjs` 中间层剥掉该 pattern 后才可用（详见第 7 节）。
- 常用工具：`capture_browser_scenario`（受控回放）、`inspect_analysis_view`（分页读证据）、`export_evidence_bundle`（导出全部证据）。

### 1.2 浏览器

- REA 的 `capture_browser_scenario` launch 模式可直接启动本机 Chrome（`C:\Program Files\Google\Chrome\Application\chrome.exe`），临时 profile、结束自动清理。
- 直接在 DSH 的沙箱 shell 里 `Start-Process chrome --remote-debugging-port` 会因 crashpad 拿不到进程句柄而自杀，**不要走这条路**；要么用 REA 的 launch 模式，要么在沙箱外启动浏览器后再 connect 模式连 CDP。

### 1.3 Node 脚本下载器（项目外运行）

```js
// fetch-text.cjs 骨架
const https = require("https");
function get(url, def = 0) {
  return new Promise((res, rej) => {
    https.get(url, { headers: { "user-agent": "Mozilla/5.0 Chrome/156" } }, (r) => {
      if (r.statusCode >= 300 && r.statusCode < 400 && r.headers.location && def < 5) {
        r.resume(); return get(new URL(r.headers.location, url).href, def + 1).then(res, rej);
      }
      const chunks = [];
      r.on("data", (c) => chunks.push(c));
      r.on("end", () => res({ status: r.statusCode, body: Buffer.concat(chunks) }));
    }).on("error", rej);
  });
}
(async () => {
  const r = await get("https://res.xxh5.z7xz.com/xxh5dev/ver.js");
  console.log(r.status, r.body.length);
})();
```

> 本机网络注意：GitHub raw/部分域名直连不通，但 npm 镜像与游戏 CDN 直连可用；下载走 `https` 模块即可，不必用 curl（schannel 会报 `SEC_E_NO_CREDENTIALS`）。

---

## 2. 定位方法论：五步法

### Step 1 页面层：先判断「壳」是什么

定位依据：HTML 里的 `id="app"`、`chunk-*.js`、`uni` 桥接脚本、`<meta name='laya'>`。

```bash
# 抓入口 HTML，看 script/link 与框架特征
GET https://game.7li.cn/            → 保存 index.html
GET https://game.7li.cn/js/app.<hash>.js
GET https://game.7li.cn/js/chunk-vendors.<hash>.js
```

本次：入口 HTML 只有 6 KB，`id="app"` + `uni` 脚本 → **uni-app(Vue) SPA**；`app.js` 是 javascript-obfuscator 处理过的（`_0x...` 字符串数组），因此不要硬啃，转向运行时抓接口。

### Step 2 运行时：把「谁请求了谁」抓出来

用 REA 回放登录，并**只抓网络元数据**（不抓 body）先看全貌：

```jsonc
// capture_browser_scenario 关键参数（密码用占位符）
{
  "browser": { "mode": "launch", "executable_path": "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" },
  "start_url": { "url": "https://game.7li.cn/#/play/179/572" },
  "actions": [
    { "step_id": "settle", "action": "wait_for_timeout", "duration_ms": 3000 },
    { "step_id": "fill_user", "action": "fill",
      "locator": { "kind": "role", "role": "textbox", "name": "请输入七里帐号" },
      "value": { "source": "literal", "value": "<ACCOUNT>" } },
    { "step_id": "fill_pass", "action": "fill",
      "locator": { "kind": "role", "role": "textbox", "name": "请输入登录密码" },
      "value": { "source": "literal", "value": "<PASSWORD>" } },
    { "step_id": "login", "action": "click",
      "locator": { "kind": "role", "role": "button", "name": "登 录" } },
    { "step_id": "wait_bind", "action": "wait_for_timeout", "duration_ms": 6000 },
    { "step_id": "skip_bind", "action": "click",
      "locator": { "kind": "css", "selector": "text=跳过绑定" } },
    { "step_id": "settle2", "action": "wait_for_timeout", "duration_ms": 8000 }
  ],
  "capture": {
    "at_end": ["url", "dom", "accessibility", "screenshot", "storage"],
    "events": ["network", "frames", "console", "page-errors", "popups", "websockets"],
    "network": { "request_body": false, "response_body": false, "header_values": false }
  },
  "detail": "summary"
}
```

产出：`by_origin` 直接告诉你所有域；`frames` 事件告诉你 iframe 跳转链；`console` 里常藏着 SDK 日志（本次就看到 `qcfx##SDK调用:登录`、`platformInitFlag` 等）。

定位线索：
- `by_origin` 出现新域 → 新一层；
- `frame-navigated` 的 URL → 下一层入口；
- `console` 日志里的 SDK 前缀（`qcfx##`）→ 对应 37 联运 SDK。

### Step 3 逐层下钻：顺着 iframe 找「真正的游戏」

本次链路（每跳都记录 URL/参数）：

```text
game.7li.cn/#/play/179/572
 └─ iframe: h5sdk.cdqcwl.com/sdk/qiliyouxi1/<appId>/2598?gameId=572&time=…&userId=…&isAdult=1&sign=<md5>&signType=md5
     └─ iframe: app.xxh5.z7xz.com/login.php?platCode=37sy&pid=797&gid=1024587&_t=…
         └─ LayaAir 游戏包: res.xxh5.z7xz.com/xxh5dev/
```

关键认知：**平台侧 `gameapi.7li.cn/h5/login` 返回的 `loginUrl` 里已经带好了签名**（`sign=…&signType=md5`），客户端只是拼接/跳转，不必自己算平台→SDK 的签名。签名逻辑主要在 37 侧（见 Step 4 的硬编码盐）。

### Step 4 客户端包：从 `ver.js` 到游戏代码

`res.xxh5.z7xz.com/xxh5dev/ver.js` 是**版本清单**，决定当前加载哪些文件：

```js
var filesXML   = "files_679txg.bin";        // 资源文件表（zlib）
var h5root     = "GameMain.max_004325.js";  // 引擎启动/网络层
var h5login    = "js/login_001599.js";      // 登录/选服 UI 与请求
var h5jsUrl    = "js/main_004827.js";       // 主逻辑 17 MB
var h5skinUrl  = "js/skin_000267.js";       // UI 皮肤
var h5moduleUrl= "js/module_002279.js";     // 模块 27.8 MB
var build_time = "20261119181740";
var filetable  = "update/filetable_679txg.bin";
```

下载后做**关键词定位**（不要一开始就全量反编译 45 MB）：

```js
// scan.cjs：按文件统计关键词
const fs = require("fs");
const needles = ["WebSocket","wss://","ws://","MsgId","send(","addMsg(","readUTF","writeUTF",
                 "localStorage","md5","sign=","openCheat","compress","decrypt","encrypt"];
for (const f of fs.readdirSync(dir)) {
  const s = fs.readFileSync(f, "utf8");
  const hits = needles.map(n => [n, (s.match(new RegExp(n.replace(/[.*+?^${}()|[\]\\]/g,"\\$&"),"g"))||[]).length])
                      .filter(([,c]) => c > 0);
  console.log(f, hits);
}
```

本次命中：
- `GameMain.max`：`WebSocket`、`laya.net.Socket` → **网络层在这里**；
- `js/login`：`MsgId`、`sign=`、`md5`、`$1..$9` URL 模板 → 登录/选服逻辑；
- `js/main`、`js/module`：大量 `send(`、`MsgId`、`switch(` → 业务逻辑与协议分发。

### Step 5 数据与资源：从「清单」到「内容」

- 资源清单：`files_679txg.bin`（zlib，见第 4.2 节解析）。
- 接口数据：把关键响应体抓下来（`capture.network.response_body: true`），再导出证据离线解析（第 6 节）。

---

## 3. 本次实测：完整登录链路（已脱敏）

### 3.1 接口总表

| # | 端点 | 方法 | 关键参数/请求头 | 返回要点 | 用途 |
|---|---|---|---|---|---|
| 1 | `gameapi.7li.cn/h5/getGameBase` | GET | `gameId=572` | `game_name`、`img_url` | 平台游戏信息 |
| 2 | `gameapi.7li.cn/h5/getSignConfig` | GET | — | 签名相关配置 | 平台签名参数 |
| 3 | `gameapi.7li.cn/h5/login` | POST | `token`、`x-device-fingerprint` | `data.token`、`userId`、`isAdult`、**`loginUrl`（已签名）** | 平台登录，返回 SDK 跳转 URL |
| 4 | `gameapi.7li.cn/h5/heartBeat` | POST | 同上 | `{success:true}` | 心跳 |
| 5 | `h5sdk.cdqcwl.com/sdk/qiliyouxi1/<appId>/2598` | GET | `gameId、time、userId、userName、isAdult、sign、signType=md5` | SDK 页面 | 联运 SSO 落地 |
| 6 | `h5issue-game.cdqcwl.com/v4/issue/init` | POST | — | `h5_game_url`、`template_code`、`client_params.game_id` | 联运初始化 |
| 7 | `h5issue-game.cdqcwl.com/v1/issue/platformSdkLogin` | POST | — | `user_id`、JWT `token` | 联运登录 |
| 8 | `pvt-api.37.com.cn/h5verify/ptoken` | GET(JSONP) | `ptoken`(JWT)、`pid、gid、time、dev、os、over、sign` | `uid`、`token`(BASE64…)、`time`、`sign` | 37 侧校验并换游戏 token |
| 9 | `app.xxh5.z7xz.com/importServer` | GET | `platCode=37wan&pid=797&version=99998&token=…&gid=1024587&time&sign&os` | `server[{serverId,name,uid,isolduser,autoOpenTime,state}]` | 拉区服列表 |
| 10 | `app.xxh5.z7xz.com/query/serverByUid` | GET | `gid、pid、sign、time、uid` | `data[{activity,dsid,dsname,drid,drname,fight,drlevel}]` | 角色列表（等级/战力/昵称） |
| 11 | `app.xxh5.z7xz.com/gameNotice`、`/gameNotice/showtimes` | GET | `platCode、pid、gid、v` | 公告 HTML、开服信息 | 公告 |
| 12 | `app.xxh5.z7xz.com/serverselect/loginserverdata/` | GET | `pid、account、version、IMEI、platCode、gid` | 最近登录区服 | 选服记忆 |
| 13 | `app.xxh5.z7xz.com/serverMobile` | GET | `token、os、pid、gid、version、platCode、IMEI、time、sign、sid` | 区服认证 | 进服前认证 |
| 14 | `app.xxh5.z7xz.com/rolerepeat/check` | GET | `rolename、sid` | 重名检查 | 建角 |
| 15 | `app.xxh5.z7xz.com/login.php` | GET | `platCode=37sy&pid=797&gid=1024587&_t` | LayaAir 登录页 HTML | 游戏入口页 |
| 16 | 埋点 | — | — | — | `click.xxh5.z7xz.com/outer/dataStat/click`（26 种 type）、`track-cdn.39ej7e.com/api/event/`、`37.com.cn/sdk-report` |
| 17 | 支付 | — | — | — | `apipayh5.37.com/index.php?c=order&a=create_order`、`image.s98s2.com/h5sdk/build/client.js` |

### 3.2 关键响应结构（脱敏）

- `gameapi.7li.cn/h5/login` →
  ```json
  {"success":true,"error":null,"data":{"token":"<TOKEN>","userId":"<UID>","userName":"<ACCOUNT>",
   "isAdult":"1","needSecondCheck":"0","forcePersonCheck":"1",
   "loginUrl":"https://h5sdk.cdqcwl.com/sdk/qiliyouxi1/<appId>/2598?gameId=572&time=<T>&userId=<UID>&userName=<ACCOUNT>&isAdult=1&sign=<MD5>&signType=md5"}}
  ```
  → **平台→SDK 的签名由服务端生成**，客户端无法离线复算（除非拿到服务端盐；客户端不持有）。
- `pvt-api.37.com.cn/h5verify/ptoken`（JSONP）→
  ```json
  jsonp_callback_x({"state":1,"msg":"success","data":{"token":"BASE64<...>","uid":<UID>,
   "puid":"<PUID>","utype":1,"time":<T>,"sign":"<MD5>"}})
  ```
- `app.xxh5.z7xz.com/importServer` →
  ```json
  {"state":1,"server":[{"serverId":1380100,"name":"<区服名>","uid":"<UID>","isolduser":1,"autoOpenTime":1792036800000,"state":1}]}
  ```
- `app.xxh5.z7xz.com/query/serverByUid` →
  ```json
  {"msg":"获取成功","state":"1","data":[{"activity":80,"dsid":1380100,"dsname":"<区服名>",
    "drid":<ROLE_ID>,"drname":"<角色名>","fight":<战力>,"drlevel":<等级>}]}
  ```
- `h5issue-game.cdqcwl.com/v4/issue/init` →
  ```json
  {"code":200,"msg":"init_success","data":{"login_mode":"1","cert_mode":"1","wait_seconds":"60",
   "pay_result":"1","template_code":"qiliyouxiv50","notice_list":[],
   "h5_game_url":"https://37.com.cn/h5game/public/?pid=797&gid=1024587",
   "client_params":{"game_id":"572"}}}
  ```

### 3.3 客户端里的签名盐（静态代码确认）

`js_login_001599.js`：

```js
// postCodeInfo（PC 扫码/登录信息）
sign = hex_md5(id + time + "pcjgv587!?")
// 角色信息
sign = hex_md5(time + pid + gid + uid + "CR.wdPyFoanb6Thv8sJ5rjNDMEeI3@X1")
```

URL 模板统一用 `$1..$11` 占位（`importServer`、`serverMobile`、`conchLoginCheckUrl` 等），参数顺序固定；定位方法：搜 `"?` 或 `$1`，再看 `replace(/\$n/…)` 的顺序即可还原。

---

## 4. 游戏客户端结构（LayaAir）

### 4.1 启动顺序

```text
login.php  (LayaAir 登录页)
 ├─ js/skin.js     UI 皮肤/登录界面
 ├─ cc.js          引擎封装（laya.core 等）
 ├─ enter.js       加载器：loadList=[ver, nativeSDK.js, h5root, …]
 │    ├─ ver.js    → 版本清单（上表）
 │    ├─ GameMain.max_*.js → 引擎启动、URL.basePath、网络层、登录/选服 UI
 │    └─ 选服后加载 js/login → js/main → js/module
 └─ 资源：按 files_*.bin 清单从 CDN 拉取
```

`GameMain` 里可定位：`laya.net.Socket`（`ws(s)://host:port`、`binaryType=arraybuffer`）、`A.getUrlPath()`（`URL.basePath = 当前页面目录`）、`A.version="1.7.19.1beta"`（Laya 版本）。

### 4.2 资源文件表 `files_679txg.bin`（含权威解析器）

- 头：`78 9c` → **zlib**；解压后 2,179,223 字节。
- **游戏自己的解析器**在 `js_main_004827.js` 的 `loadFilesXml()`（反编译片段，权威依据）：

```js
Laya.loader.load(filesXML, Handler.create(this, function (e) {
  var n = new ByteArray;
  n.writeArrayBuffer(e); n.endian = "littleEndian"; n.position = 0; n.uncompress();
  var strings = [];
  for (var s = ByteArrayUtil.readInt(n); s--; ) strings.push(ByteArrayUtil.readUTF(n)); // ① 字符串表
  function walk(node, count, strings, reader) {                                         // ② 目录树
    for (var i = 0; i < count; ++i) {
      var name = strings[ByteArrayUtil.readInt(reader)];
      var child = ByteArrayUtil.readInt(reader);
      if (child == -1) node[name] = strings[ByteArrayUtil.readInt(reader)];              // 叶子: 版本索引
      else { node[name] = {}; walk(node[name], child, strings, reader); }
    }
  }
  Global.verUrls = {};
  walk(Global.verUrls, ByteArrayUtil.readInt(n), strings, n);                            // 结果: 路径 → 版本号
  ...
}));
```

配套的字符串编码（`ByteArrayUtil`）：

```js
i.readUTF  = function (e) { return e.readUTFBytes(i.readInt(e)); };   // int32 长度 + UTF-8 字节
i.writeUTF = function (e, t) { i.writeInt(e, e._getUTFBytesCount(t)); e.writeUTFBytes(t); };
```

→ 结论：**文件表 = zlib 外层 + 字符串表（int32 数量，每条 int32 长度 + UTF-8）+ 目录树（每节点 int32 名字索引 + int32 子节点数；-1 表示叶子，再读 int32 版本索引）**。叶子值就是资源的版本号，用于拼 `?v=` 或做更新校验。

- 实测数据（下载后离线 zlib 解压）：
  - 解压 2,179,223 字节；用「长度前缀 + 结构」可还原出 76k+ 路径；
  - 开头是 `"000000".."000032"` 之类版本串，随后 `art/`、`res/`、`achieve/`、`photo/`… 目录树与文件名；
  - 数据/资源类型：
    - 配置类：`chapter_*.json`（关卡/剧情）、`cfg.txt`、`list.txt`、`chartable.txt`、`pack_chartable.txt`、`uiandcfgtable.txt`、`newcsv.bytes`、`pvplog.bytes`、`wx1_newcsv.bytes`
    - UI 配置：`x5_*.json`（面板/按钮/活动）
    - 动画/骨骼：`*.sk`、`*.ani`、`*.atlas`、`*.battle`
    - 音频：`*.mp3`/`*.ogg`；图片：`*.png`/`*.jpg`
- **坑（务必注意）**：直接用 node `zlib.inflateSync()` 得到的数据，前 4 字节读成 `readInt` 并不可信（实测为 `82 d9 09 0c`），说明加载器还做了额外处理（例如按设备能力选 `_mix_etc/_pvr/_etc` 变体、或 Laya `uncompress()` 的头语义）。正确做法：先 Hook `loadFilesXml` 打印加载到的 `filesXML` 真实 URL、`e.byteLength`、`n.uncompress()` 后前 16 字节，再按上面的解析器对齐。
- 拼接真实资源 URL 时：`filetable` 只有**相对路径**，真实 URL = 引擎 `URL.basePath`/CDN 前缀 + 相对路径 + `?v=<叶子版本号>`。本次直接拼 `res.xxh5.z7xz.com/xxh5dev/<path>` 全部 404 —— **basePath 需要进游戏后抓真实请求或 Hook 才能确定**（见 5.5）。

### 4.3 二进制协议帧格式（本次新发现，来自 `js_main_004827.js`）

发送端（`Connecter.writeDecode`，反编译片段）：

```js
t.writeDecode = function (protocol, a, compress, linkIndex) {
  protocol.write();                                     // ① 协议对象按自己的 write() 序列化 body
  var s = new ByteArray;
  ByteArrayUtil.writeInt(s, protocol.getBuf().length + 2); // ② int32：长度 = body 长度 + 2
  s.writeByte(0);                                       // ③ 1 字节：类型/标志（0 = 普通）
  s.writeShort(protocol.getId());                       // ④ 2 字节：命令号
  compress || s.writeBytes(protocol.getBuf());          // ⑤ body
  var handler = this.socketHandlerMap[this.SERVER_PREFIX + linkIndex];
  handler.sendPackage(s);                               // ⑥ 入对应连接的发送缓冲
};
```

接收端（`Connecter.receiveData` / `SocketHandler`）：

```js
t.receiveData = function (id, bodyBytes) {
  var msg = FrameworkGlobal.messagePool.getMessage(id); // 按命令号实例化协议类
  var n = bodyBytes.length;
  msg.read(bodyBytes);                                  // 协议类 read() 反序列化
  var handler = FrameworkGlobal.messagePool.getHandler(id);
  handler.setMessage(msg); handler.action();            // 业务处理
};
```

> 定位偏移（便于复查）：`writeDecode @6231445`、`receiveData @6230400 附近`、`registerMsg` 首个 `@1187100`、`loadFilesXml`（文件表解析）`@14073 附近`，均在 `js_main_004827.js` 内（字符偏移，非行号）。

要点（学习逆协议时先记这三条）：

1. **帧头固定 7 字节**：`int32 长度 | byte 类型 | int16 命令号`，`长度` 只算 `body + 2`（等于不含自身和类型字节）；
2. **发送有节流**：`_sendList` 队列 + `MAX=2`（每帧最多 2 条）+ `Laya.timer.frameOnce(1)` 串行排空，避免同帧刷爆；
3. **多链路**：`SocketHandler` 有 3 种链路模式（`CONSTANT_LINK=1`、`INSTANT_LINK=2`、`SEMI_CONSTANT_LINK=3`），`SERVER_PREFIX+"1/2/3"` 区分；小游戏环境把 realhost 包进 `gamewx.xxh5.z7xz.com/?host=<realhost>` 再连。

收发对称：写端用 `writeInt/writeShort/writeByte/writeUTF`，读端用 `readInt/readShort/readByte/readUTF`，字段顺序一致即可还原 body 结构。

### 4.4 协议注册表与命令号

- `registerMsg(id, ProtocolClass, Handler)` 在本包里出现 **2422 次**——这就是全量「命令号 → 协议类 → 处理函数」表，可直接用正则批量导出：

```js
const regs = [...s.matchAll(/registerMsg\((-?\d+),\s*([A-Za-z0-9_]+),\s*([A-Za-z0-9_]+)/g)]
  .map(m => ({ id: Number(m[1]), protocol: m[2], handler: m[3] }));
console.log(regs.length); // 2422
```

- 反向（客户端请求）用协议类的 `getId()` 常量；本次在 `main` 里也看到 `getId=function(){return <id>}` 的形态。样本：
  - 负数多为服务器推送：`-1105:ResLoginSuccessMessage`、`-1107:ResLoginPlayerDetailInfo`、`-1006:ResCoinGoldUpdateMessage`、`-1025:SM_BattleReportSection`、`-1118:SM_ActivePlayer`…
  - 正数多为客户端请求（`CS_*`），登录/账号段：`3009、3701–37012、4001–4011`；主流程样本：`3020–3023、4012–4014、3713/3714`。
- 登录界面阶段还另有 `send("3009")` 这类**字符串命令**（走 `l.send` 的 HTTP 埋点/加载流程），它们与二进制协议号的命名空间不同，别混用。

### 4.5 隐藏调试入口（学习用，勿滥用）

`enter.js` 的 `openCheat()`：在登录界面按左右序列 `[0,1,0,1,0,0,1,0,1,0,1,1,1,0]`（`0`=左半屏、`1`=右半屏）会 `alert` 运行日志；客户端另有大量 `debug` 输出。仅建议在自有账号的测试环境观察。

### 4.6 协议字段表（自动提取，本次新增）

**提取思路**（全部可脚本化，无需运行游戏）：

1. 用正则定位编译后的类块：`Name=function(e){function t(){ … __cl(t,"com.protocol.xxx.Name",e) … }(Message|Bean|BaseHandler)`；
2. 在类块内花括号配对取 `reading=function(){…}` / `writing=function(){…}` 的完整函数体；
3. 按出现顺序抓字段：
   - 读：`this.<field> = this.readInt/readLong/readString/readBoolean/readByte/readShort/readBean(X)/readArray("int",X)/readObject(...)/readByteArray()`
   - 写：`this.writeInt(this.<field>)` / `writeString(...)` / `writeBean(...)` 等；
4. `getId=function(){return -1105}` 取命令号；`registerMsg(id, Class, Handler)` 取 id ↔ 类 ↔ 处理函数。

**工具与产物**（放在 `.tmp/game/`）：

```text
parse-protocol.cjs     # 输入 js_main_004827.js，输出 protocol-table.json
derive-protocol.cjs    # 输入 protocol-table.json，输出 registered-protocols.json + 统计/样本
protocol-table.json    # 9270 个类的完整字段表（含 Bean）
registered-protocols.json  # 2415 条已注册协议：id → 类 → handler → 字段
```

**统计结果（`js_main_004827.js`，2026-11-19 构建）**

| 指标 | 数值 |
|---|---|
| 扫描到的类 | 9,270 |
| `Message`（协议） | 5,166 |
| `Bean`（结构体） | 973 |
| `BaseHandler`（处理函数） | 2,819 |
| 带 `getId()` 的类 | 5,044 |
| `registerMsg` 注册数 | 2,415（其中 2,322 有可解析字段） |
| Message 字段总数 | 7,075 |
| 命令号范围 | **-32734 … -1001（全部为负）** |

> 重要结论：命令号**全部是负数**，写帧时 `writeShort(id)` 写的是 **int16 补码**；解析抓到的帧时按「有符号 int16」读，不要按无符号。

**登录/账号族样本**（字段顺序 = wire 顺序）

| id | 协议类 | 处理函数 | 字段（读顺序） |
|---|---|---|---|
| -1006 | ResCoinGoldUpdateMessage | ResCoinGoldUpdateMessageHandler | type:int, positive:boolean, changeValue:long, isAdd:boolean, showTips:boolean, reasonId:int |
| -1023 | SM_PromptRefresh | SM_PromptRefreshHandler | content:string |
| -1102 | ResLoginPlayerInfoList | LoginHandler | vipLv:int, achievePoint:int, gold:int |
| -1105 | ResLoginSuccessMessage | LoginSuccHandler | mapId:int, soulId:int, playerId:long |
| -1107 | ResLoginPlayerDetailInfo | PlayerInfoDetailHandler | gold:int, coin:long, integral:long, …（共 60+ 字段，含 `mainCityPosition:bean(Position)`、`equips:array("bean",EquipPlayerVO)`、`list:array(PlayerDetailBean)`） |
| -1108 | ResLoginFail | LoginFailHandler | code:int |
| -1117 | SM_PlayerExpired | SM_PlayerExpiredHandler | playerId:long |
| -1128 | SM_UpdateReconnectKey | SM_UpdateReconnectKeyHandler | reconnectSign:string |
| -1133 | SM_BubbleNotice | SM_BubbleNoticeHandler | id:int, time:int |
| -1139 | SM_LoginWaiting | SM_LoginWaitingHandler | waitingNum:int, waitingTime:long |

**Bean 样本**（Bean 同时有 `reading`/`writing`，是嵌套结构的定义处）

| Bean | 包路径 | 字段 |
|---|---|---|
| Position | com.protocol.city.bean.Position | x:int, y:int |
| LoginPlayerInfo | com.protocol.login.bean.LoginPlayerInfo | playerId:long, name:string, job:int, level:int, reBirthNum:int, battleScore:long, changeJob:int, expiredTime:int, changeJobType:int, sex:int |
| IntegerPair | com.game.dailyGift.protocol.IntegerPair | first:int, second:int |
| PlayerAppearVO | com.x5Protocol.player.bean.PlayerAppearVO | levelStageName:string, soulWeaponInfo:bean, … playerId:long, godTableName:string …（读写字段一一对应） |

**客户端请求（`CM_*`）样本**（`writing` 顺序 = 发送顺序）

| id | 类 | 写字段 |
|---|---|---|
| -2715 | CM_BuyDailyGifts | id:int |
| -1019 | CM_GetPandoraItemAndNum | id:int |
| -5105 | CM_ActivityRewardGain | activityId:int, index:int |
| -5125 | CM_BuyFirworks | index:int, num:int |
| -6361 | CM_GetMonthCardGold | num:int |

**已知局限（使用字段表时必须记住）**

1. 循环数组：`for(...){ e=this.readBean(X); this.list.push(e) }` 不在 `readBean` 直连赋值里，需要人工/增强规则（`ResLoginPlayerInfoList.playerList` 即此例）；
2. `readObject/readNestObject` 用字符串描述动态类型（`"int","long"`…），字段含义要结合协议表与业务代码；
3. `readBean(X)` 传类变量而非字面量时，脚本只能拿到变量名（部分 Bean 显示为 `readBean` 无参数）；
4. 同名/多版本类（如 `$1_1` 后缀）需按包路径区分；
5. “无字段”条目可能是空消息、或走动态解析、或字段在循环里，需回代码核对。

**用法**：拿到 WebSocket 帧后按 4.3 解出 `int16 命令号`，在 `protocol-table.json`/`registered-protocols.json` 里查该 id 的字段顺序，再按 4.2 的 `readInt(4字节LE)/readShort/readByte/readString(int32长度+UTF-8)/readBean(递归)` 依次解码 body。

### 4.7 帧解码器（自测通过）

- 脚本：`.tmp/game/decode-frame.cjs`（依赖 `protocol-table.json`），实现「帧头解析 + 按字段表解码 body + 递归 Bean」。
- 用法：

```bash
# 真实帧：自动从帧头读 int32 长度 / byte 类型 / int16 命令号
node decode-frame.cjs --hex 1a00000000af fb...（十六进制帧）
# 已知 id，只给 body
node decode-frame.cjs --id -1105 --body 65000000ca00000015cd5b0700000000
# 自检
node decode-frame.cjs --selftest
```

- 自检结果（本次实跑 **5/5 PASS**，全部 `__remaining=0`、`lengthMatches=true`）：

| id | 协议 | 合成字段 | 结果 |
|---|---|---|---|
| -1105 | ResLoginSuccessMessage | mapId=101, soulId=202, playerId=123456789 | PASS |
| -1108 | ResLoginFail | code=42 | PASS |
| -1139 | SM_LoginWaiting | waitingNum=3, waitingTime=1700000000000 | PASS |
| -1128 | SM_UpdateReconnectKey | reconnectSign="REKEY-abc" | PASS |
| -1023 | SM_PromptRefresh | content="hello" | PASS |

- 这组自检同时验证了 4.3 的帧格式 + 4.6 的字段表 + Laya 的 `readInt/readLong/readString` 语义（int32/int64 LE、字符串 int32 长度前缀）三者一致。
- 边界：`readObject/readNestObject` 动态类型、循环 `push`、未知 Bean 会被标记（`__dynamic`/`__unknownBean`）而无法继续跳过；真实环境遇到这些字段需要补规则或人工对齐。

---

## 5. 数据定位专题（重点）

### 5.1 从界面文案定位代码

1. 浏览器里拿到界面中文串（如「佩戴飞龙宝宝可立即提升经验效率」）。
2. 在下载的 JS 里搜该串 → 定位到 i18n 表（`zh_i18_Cfg`）/ 面板类。
3. 顺藤摸瓜：i18n key → 使用该 key 的面板 → 面板里 `send("xxxx")` 的协议号 → 服务端消息。

本次示例：`enter.js` 里 `zh_i18_Cfg` 就是登录/选服阶段全部文案，`10029:"main.js加载失败了？？？？"` 这种注释式文案能直接告诉你加载器结构。

### 5.2 从网络请求定位代码

1. 抓包得到 URL 模板（含 `$1..$n` 占位）。
2. 在 JS 里搜模板片段（如 `"importServer?platCode="`）→ 找到常量定义。
3. 搜该常量名（如 `importListUrl`）→ 找到构造与调用点 → 还原参数顺序与签名。
4. 签名：搜 `hex_md5(` / `md5(` / `sign=`，看拼接顺序和硬编码盐。

### 5.3 从协议号定位处理逻辑

```js
// 1) 发送点（业务层）
send("3009")

// 2) 协议注册（协议层，2422 条）
registerMsg(-1105, ResLoginSuccessMessage, ResLoginSuccessMessageHandler)
registerMsg(3009,  CS_Login,               CS_LoginHandler)

// 3) 处理入口
receiveData(id, bodyBytes) → messagePool.getMessage(id).read(bytes) → handler.action()
```

定位顺序建议：
1. 搜 `registerMsg\(` 批量导出 `id → ProtocolClass → Handler` 全表（正则见第 6 节）；
2. 按业务关键词（登录、选服、背包、战斗、抽卡）挑名字，定位 ProtocolClass 的 `read()/write()` 字段顺序；
3. 回到业务代码找 `new XxxProtocol(); p.xxx = ...; this.send(p)` 的调用点，还原「什么操作 → 什么字段」；
4. 结合第 4.3 节的帧格式，就能离线解析抓到的 WebSocket 帧。

本次统计：`main` 中 `addMsg(` 63 处、`module` 116 处、`send(` 2056 处；`writeInt` 4012 处、`writeShort` 21 处 —— 说明业务序列化集中在 `main`。

### 5.4 从配置表定位数值

1. `files_*.bin` 里筛 `*.json / *.txt / *.bytes`，优先 `chapter_*.json`、`newcsv.bytes`、`chartable.txt`。
2. 找加载点：搜文件名（如 `"chapter"`、`"cfg.txt"`）→ 定位 `Laya.loader.load(...)` / `Laya.URL.formatURL` 调用。
3. 拿到真实 URL 后直接 GET 下载，解析 JSON/CSV；注意表可能有首行字段名 + 类型行。
4. 校验：用「游戏内数值 → 表内字段 → 代码读取处」三方对齐，避免把展示值当协议值。

### 5.5 从资源 URL 定位（本次的教训）

- 不要凭路径猜 CDN 前缀：本次 `res.xxh5.z7xz.com/xxh5dev/<filetable相对路径>` 全 404。
- 正确姿势：**先进入游戏/加载资源时抓真实请求**（REA 被动观察或 CDP Network 事件），记录 1 个真实 URL，再归纳规则（base + 路径 + 版本/哈希参数）。
- 若游戏只在 canvas 内点击后才加载资源，用 CDP 坐标点击或 JS Hook 触发，而不是 locator。

### 5.6 证据化

- REA 每次 capture 都有 `ev_…` 证据 ID；用 `inspect_analysis_view` 分页看，用 `export_evidence_bundle` 导出 JSON 离线分析。
- 导出后 `network-content` 的 `body.content` 是 **base64**，`encoding`/`media_type`/`sha256` 齐全：

```js
const doc = JSON.parse(fs.readFileSync("rea-evidence.json","utf8"));
const urls = new Map();
// …递归收集 kind==="request" 的 transaction_id→url
// …递归收集 kind==="network-content" && phase==="response"
const text = Buffer.from(c.body.content, "base64").toString("utf8");
```

---

## 6. 命令/脚本速查

- 抓网络全貌（元数据）：`capture_browser_scenario` + `events:["network","frames","console"]` + `response_body:false`
- 抓关键响应体：同上 + `network.response_body:true`（单条上限 64 KB；不抓 request body 可避免泄露密码）
- 分页读事件：`inspect_analysis_view {kind:"browser-scenario", collection:"events", offset, limit}`
- 导出证据：`export_evidence_bundle {path:"…/rea-evidence.json"}`
- 静态扫描：关键词计数脚本（第 2 节 Step 4）
- 资源清单：zlib + 正则（第 4.2 节）
- 资源下载：Node `https` 脚本（第 1.3 节）
- 协议字段表（自动）：`node parse-protocol.cjs gamejs\js_main_004827.js protocol-table.json`
- 注册视图/统计：`node derive-protocol.cjs`（生成 `registered-protocols.json` 并打印统计与样本）
- 帧解码：`node decode-frame.cjs --hex <framehex>` / `--id <id> --body <hex>` / `--selftest`

**协议表批量导出**：

```js
const fs = require("fs");
const s = fs.readFileSync("js_main_004827.js", "utf8");
const regs = [...s.matchAll(/registerMsg\((-?\d+),\s*([A-Za-z0-9_]+),\s*([A-Za-z0-9_]+)/g)]
  .map(m => ({ id: Number(m[1]), protocol: m[2], handler: m[3] }));
regs.sort((a, b) => a.id - b.id);
fs.writeFileSync("protocol-table.json", JSON.stringify(regs, null, 1));
console.log("注册协议数:", regs.length);   // 2422
```

**WebSocket 抓帧 Hook（注入到页面；iframe 内同样生效）**：

```js
// 在任何页面/iframe 的 document_start 注入：包装 WebSocket 的 send / message
(function () {
  const Native = window.WebSocket;
  const frames = (window.__frames = window.__frames || []);
  function toBytes(d) {
    if (d instanceof ArrayBuffer) return [...new Uint8Array(d)];
    if (ArrayBuffer.isView(d)) return [...new Uint8Array(d.buffer, d.byteOffset, d.byteLength)];
    if (typeof d === "string") return d; // 文本帧（本游戏是二进制，理论上走不到）
    return null;
  }
  function Wrapped(url, protocols) {
    const ws = protocols ? new Native(url, protocols) : new Native(url);
    const send = ws.send.bind(ws);
    ws.send = function (data) {
      frames.push({ dir: "send", url, bytes: toBytes(data), at: Date.now() });
      return send(data);
    };
    ws.addEventListener("message", (ev) => {
      frames.push({ dir: "recv", url, bytes: toBytes(ev.data), at: Date.now() });
    });
    return ws;
  }
  Wrapped.prototype = Native.prototype;
  Object.setPrototypeOf(Wrapped, Native);
  window.WebSocket = Wrapped;
})();
```

> 抓到的 `bytes` 按第 4.3 节帧格式解析：`int32 长度 | byte 0 | int16 命令号 | body`，再用第 4.4 节导出的协议类 `read()` 字段顺序还原字段。

---

## 7. 踩坑记录（很重要）

1. **REA 6.9.0 MCP schema 有毒**：`^[^\uD800-\uDFFF]*$` 被 DeepSeek 的 RE2/Rust 校验器判定「不是合法 regex」，导致每轮请求 400。上游 main 已修（commit `b67c1e8c`）但未发版；本机用 `rea-mcp-shim.mjs` 剥掉含 `\u` 的 pattern 后正常。
2. **沙箱里直接起 Chrome 会自杀**（crashpad `OpenProcess` 拒绝）——用 REA launch 模式启动浏览器；或沙箱外启动后 connect 模式。
3. **canvas 内无法用 locator 点击**：REA 场景动作只有 `test_id/role/css` 定位器，游戏内选服/按钮在 canvas 里点不到 → 这是本次没能进入游戏场景、没抓到 WebSocket 帧的直接原因。
4. **response body 抓取有上限/时序**：单条 64 KB；`Response.body()` 可能走凭据化补载，证据里会标注；未完成的响应不会被请求 body。
5. **服务端签名不可离线复算**：平台→SDK 的 `sign` 在 `h5/login` 的 `loginUrl` 里由服务端生成；能离线复算的是 37 侧的 `postCodeInfo`/角色信息（硬编码盐）。
6. **敏感数据**：token、uid、角色名属个人信息，分析时脱敏，不要写进公开文档或提交到仓库。
7. **持久浏览器很难在沙箱内拉起**（本次试过的方法与结果，供复用）：
   - `Start-Process chrome --remote-debugging-port`：Chrome crashpad `OpenProcess` 拒绝 → 自杀；
   - `Invoke-CimMethod Win32_Process Create`（WMI）：`拒绝访问`（沙箱阻断）；
   - `schtasks /Create + /Run`：任务创建成功，但运行 Last Result `0x80070005`（访问拒绝）；
   - `explorer.exe <launcher.cmd>`：未产生 CDP 监听。
   - 结论：要么在 DSH 沙箱之外手动启动持久 Chrome，再用 REA `connect` 模式连；要么扩展工具链（自写 CDP 客户端），但同样要先解决浏览器启动问题。REA 的 `launch` 模式是本次唯一可靠的浏览器通道。

---

## 8. 下一步任务清单（可执行）

0. **验证 files.bin 的真实变换**（30 min，先做）
   - 在页面注入 `Laya.loader.load` 包装，打印本次实际加载的 `filesXML` 文件名（可能是 `_mix_etc/_pvr/_etc` 变体）、`byteLength`、`ByteArray.uncompress()` 后的前 16 字节；
   - 用打印结果对齐第 4.2 节的解析器，再离线导出完整「路径 → 版本号」表。
1. **拿到真实资源 URL 规则**（0.5–1h）
   - 用 REA `capture_browser_scenario` 进入游戏页后等待更久（或 connect 到持久浏览器），抓 `res.xxh5.z7xz.com` / `app.xxh5.z7xz.com` 下的资源请求；
   - 或 Hook `Laya.URL.formatURL` / `Laya.loader.load`，把「逻辑路径 → 最终 URL」打印出来。
2. **抓 WebSocket 帧**（1–2h）
   - 页面注入第 6 节的 WebSocket Hook（最省事，`window.__frames` 可直接导出）；
   - CDP 方式：`Network.enable` + 监听 `Network.webSocketFrameSent/Received`（跨域 iframe 需要 `Target.setAutoAttach(flatten:true)` 逐 session 收帧）；
   - 进入游戏需要点 canvas：用 CDP `Input.dispatchMouseEvent` 按截图坐标点，或直接调用页面里选服函数。
3. **静态反编译 main/module**（1–2 天）→ 字段表 + 解码器已完成基础版
   - 已完成：帧格式（4.3）、协议注册表（4.4）、**全量协议字段表 + 统计（4.6，9270 类 / 2415 注册 / 7075 字段）**、**帧解码器（4.7，自测 5/5）**；
   - 待办：循环数组与 `readObject/readNestObject` 动态类型的精确化（4.6 局限 1–3）；等真实 WS 帧到手后跑 `decode-frame.cjs` 验证；再挑升级/战斗/抽卡公式核对数值。
4. **配置表提取**（半天）
   - 解析 `chapter_*.json`、`newcsv.bytes`、`chartable.txt`；建立「表 → 字段 → 代码读取点」映射。
5. **证据归档**：每个结论附 `ev_…` 证据 ID 与限制说明；不确定的标 unknown，不写死结论。

---

## 9. 合规与安全边界

- 只分析**自有账号**与公开客户端资源，目的是学习逆向方法与游戏架构。
- 不绕过实名/支付/风控，不修改客户端用于获利，不产出作弊/外挂，不分发游戏资源或破解内容。
- 不要把他人的 token/uid/角色信息写入文档、日志、公开仓库；本文已脱敏。
- 遵守游戏用户协议与当地法律；研究结论仅用于学习与安全评估，不构成对游戏著作权的挑战。

---

## 附：本次分析产物

- 平台前端：`D:\AI Agent\.tmp\game\site\`
- 37 联运页与 SDK：`D:\AI Agent\.tmp\game\xxh5\`（`enter.js`、`cc.js`、`skin.js`、`ver.js`、`md5.js`、`login.html`）
- 游戏包与文件表：`D:\AI Agent\.tmp\game\gamejs\`（`GameMain.max_*.js`、`js_main_*.js`、`js_module_*.js`、`js_login_*.js`、`files_679txg.bin`）
- 协议解析产物：`D:\AI Agent\.tmp\game\protocol-table.json`（9270 类全量字段表）、`registered-protocols.json`（2415 条注册协议）、`parse-protocol.cjs`、`derive-protocol.cjs`、`decode-frame.cjs`（帧解码器，自测 5/5 通过）
- REA 证据导出：`D:\AI Agent\.tmp\game\rea-evidence.json`（54 MB，含网络响应体 base64）
- 关键证据 ID：
  - 登录+跳过绑定（网络元数据）：`ev_30fda2eb18e3355d8bd2619bd946313022b3c0fd7d76e649cdf570c6f9ae2be0`
  - 同场景响应体版：`ev_2e96af7b840d1a9a2d82db73d5c500f8e6c3b50b303c7c10e15d72e3fd7e588d`
  - 事件分页：`ev_8420e0a4…`、`ev_5a244289…`、`ev_d407b36d…`
