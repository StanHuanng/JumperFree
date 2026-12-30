# JF2 V0.1 主机与内存设备规范

本规范与 `software/host/src/jumperfree/host/jf2.py`、`jf2_session.py`、`mock_device.py`、
[固件 C core](../firmware/) 和固定 [JF2 向量](vectors/) 同步，主机与设备逐字节对齐。
Python MockDevice 与 C host backend 的开关、故障和 BBM 均为内存模型，**未经硬件验证**。影子不能证明物理通断；
无 ADC、探针或电流检测，不宣称过流保护。

## 帧、类型与兼容边界

请求为 `JF2 <命令 tokens>\n`，总长最多 512 字节（含 LF）；载荷只能是 ASCII `0x20..0x7e`，token 非空，以恰好一个空格分隔，无首尾空格。JF2 不接受 CRLF。十进制字段为规范 uint32：`0` 或 `[1-9][0-9]*`，最大 4294967295，不允许正负号、前导零。nonce、CRC、RGB 是十六进制字段，不受十进制前导零限制。命令区分大小写。

成功：`JF2 OK <命令> [回显参数] [key=value ...]\n`。错误：`JF2 ERR <CODE> <ASCII 消息> [f=<hex>]\n`。key 语法为 `[a-z][a-z0-9_]*`，值非空，可含 `=`；不能重复 key，不能在 key/value 后放位置参数。主机保留所有未知 key，调用方忽略不认识的字段。CRC 输出恰好八位小写十六进制，输入接受大小写；故障值为不补零的小写十六进制。

`encode_jf2(tokens)` 的参数不含 `JF2`；返回 bytes，并检查帧、已知命令数量和十进制字段。未知命令可编码，由设备返回 `UNSUPPORTED`。`parse_jf2_response` 返回冻结的 `Jf2Response(ok, cmd, args, kv, err_code, message)`：`cmd` 是一到两个字符串的 tuple，`args` 为回显字符串 tuple，`kv` 为只读映射。成功时 `ok=True, err_code=None, message=""`；与 JF1 一样，设备 ERR **直接抛** `HostError("DEVICE_ERROR", 消息, device_code=CODE)`，不返回 `ok=False` 对象。格式错误抛 `MALFORMED_RESPONSE`。消息保留故障尾字段，与 JF1 的错误信封规则一致。

JF1 的解析、HostSession、LED 值和错误字节永久冻结，MockDevice 直接复用 MockTransport 的 JF1 路径，两种协议共用 16 个 RGB 值。冻结的 jf1.vec 还包含 `JF2 STATUS`、`JF2 CLR -1`、`JF2  STATUS` 三种错误前缀测试。因此 **JF2 前缀加旧 LED 命令名 SET/CLR/CLRALL/STATUS**（前缀后一个或多个空格）仍走 JF1 拒绝路径，返回原 JF1 错误字节；这些名字不作为 JF2 命令。新协议用 `SW STATUS`、`LED BATCH`。其他未知 JF2 命令返回 JF2 UNSUPPORTED。此兼容例外必须在 C 分发器中保留。

## 开关 token 与影子

本节、命令表和冲突规则里的芯片数、坐标范围、LED 数和输出长度按 board=v01 写。board=mini 的差异见下文[板级 profile](#板级-profile)。

- 通：`+c:x:y@tag`，c=0..1，x/y=0..7，tag=1..15，均为规范十进制。
- 断：`-c:x:y`，不能带 tag；内部 SwitchOp 的 break tag=0。
- `parse_switch_op` / `encode_switch_op` 使用冻结的 Crosspoint / SwitchOp；编码也接受具有相同属性的板级对象，不导入 board。
- `commit_crc(tokens)` 是按帧 seq、帧内顺序拼接每个 `token + LF` 的 zlib 兼容 CRC32，返回整数。空序列为 0。

复用 [影子格式](../docs/arch/shadow.md)：每芯片 128 bit，bit=x*8+y，字节序为 little-endian。CRC 输入为 chip0/chip1 各 16 字节位图，然后每芯片 128 个 tag 的 nibble 打包（偶索引为低 nibble），共 160 字节。x=8..15 保留且为零。`SW STATUS` 的 c0/c1 各为 32 hex。`SW TAGS` 仅传每芯片 **已使用的 64 个交叉点**，t0/t1 各 32 字节 / 64 hex；每字节低 nibble 仍对应偶数 bit，保留的后 64 个 tag 不传，但仍参与影子 CRC。

## 板级 profile

C 核心（`firmware/src` + `firmware/include`）在编译期选择一个板级 profile，定义在 `firmware/include/jf2_board.h`。不加定义时为 v01；`-DJF2_PROFILE_MINI` 选 mini。两种 profile 的帧、命令、错误码、错误消息、事务和故障规则完全相同，只有下表的拓扑参数不同。

| 项 | board=v01（默认） | board=mini |
| --- | --- | --- |
| HELLO / INFO | `chips=2 board=v01` | `chips=7 board=mini` |
| 芯片 c | 0..1 | 0..6：0..5 = U301..U306，6 = U307（服务芯片） |
| X | 0..7，FLIPk，每片私有 | 0..15 = BUS0..15，所有芯片共用 |
| Y | 0..7 = Y0..Y7 公共通道，两片共用 | 0..7，每个 Y 是一个 Clip（FLIP `8*c+y`），每片私有 |
| 服务芯片限制 | 无 | c=6 只接受 y=6（TEST_SRC：PB8 经 1.5 kΩ，信号级约 3.3 V）和 y=7（SVC_GND）；其他 y 的通、断都返回 `BAD_ARG invalid switch operation` |
| 冲突检查（SAFETY_SHORT） | `x_owner[(chip,x)]` + 共用的 `y_owner[y]` | 共用的 `x_owner[x]` + `y_owner[(chip,y)]` |
| 影子 / CRC 输入 | 2×16 字节位图 + 2×64 字节 tag = 160 字节 | 7×16 字节位图 + 7×64 字节 tag = 560 字节 |
| `SW STATUS` | `c0= c1=`，各 32 hex | `c0=` .. `c6=`，各 32 hex |
| `SW TAGS` | `t0= t1=`，各 64 hex（只传 x 0..7 的 64 个 tag） | `t0=` .. `t6=`，各 128 hex（全部 128 个 tag）；整行 939 字节（含 LF） |
| `LED BATCH` | n=0..16，clip=0..15 | n=0..48，clip=0..47（clip 号 = FLIP 号） |
| 启动清 LED | 16 颗 | 48 颗 |
| 响应缓冲 | 512 字节 | 1024 字节（请求帧仍最多 512 字节）；mini 主机必须接受最长 1024 字节的应答行 |
| `MEAS`（测量） | 不支持：`UNSUPPORTED no sensing hardware`，caps 不含 meas | 支持，caps 为 `led,sw,txn,lease,meas`，见下文 [MEAS](#meas-测量-clip-电压) |

两种 profile 都按下面的共同规则解析：

- 操作 token 的每个数字都是规范十进制（`0` 或无前导零），按 profile 的上限检查。v01 的接受集合与旧的定长解析完全相同，共享向量不变。
- 影子布局相同：每芯片 128 bit（CH446Q 的 16×8 全阵列），bit=x*8+y；先放全部芯片的位图，再放全部芯片的 tag 表。v01 的 x=8..15 保留且为零。
- 冲突规则的含义相同：被多片芯片共用的线跨芯片检查，私有线按芯片检查。mini 中，一个 BUS 上的所有闭合点（含 U307 的 TEST_SRC / SVC_GND）必须同一个 tag；一个 Clip 接到多个 BUS 时也必须同一个 tag。
- JF1 旧 LED 命令在两种 profile 下都只处理 clip 0..15，JF1 字节保持冻结。

Python 主机按 HELLO 的 `board=` 选 geometry（`software/host/src/jumperfree/core/geometry.py`：`V01`、`MINI`）。`jf2.py` 的开关 token 解析、`commit_crc`、`core/shadow.py`、`DeviceClient` 的 STATUS/TAGS 解析和 LED BATCH 范围、`MockDevice` 的应答与 SAFETY_SHORT 都按 geometry 工作；mini 应答行最长 1024 字节。共享向量仍只覆盖 v01。mini 空影子 CRC 为 `32c5f669`，与实板 `SW STATUS` 一致（2026-11-28）。

C 核心的 mini 行为由 `firmware/host_test/core_tests_mini.c` 覆盖（`make -C firmware test-mini`）。

### MEAS：测量 Clip 电压

`MEAS clip window_ms` 读一个 Clip 上的电压，clip = 0..`JF2_CLIPS-1`（FLIP 号），window_ms = 0..1000。

- 板级钩子 `Jf2Hw.measure` 可选。为 NULL 时（v01、内存后端）应答 `UNSUPPORTED no sensing hardware`，HELLO/INFO 的 caps 不含 `meas`。
- 需要 HELLO 后的会话（否则 `SAFE_MODE`）；STAGING 中为 `BUSY transaction open`；clip 或 window 越界为 `BAD_ARG invalid clip or window`；参数个数或格式错误为 `BAD_FRAME`。
- 应答：`MEAS clip mv=<int> min=<int> max=<int> n=<样本数> bus=<x> temp=<0|1>`。mv 是窗口内均值，min/max 是单次样本的极值；window_ms=0 时只取一次 16 点平均，三者相同。mv 可为负。
- 路径：Clip 已在某个 net 里时，用它的 BUS（temp=0）；否则从 BUS15 往下找一条空闲 BUS，临时闭合这个 Clip 到该 BUS 的开关（temp=1）。然后闭合 U307 Y4（MEAS_A），等待 30 ms，采样，再按原样断开。所以影子、epoch、CRC 和 tag 都不变。没有空闲 BUS 时应答 `BUSY no free BUS`。
- 前端（JumperFree mini）：Vadc = 0.2545 × Vbus + 0.5758 × VDDA，输入约 1 MΩ，量程约 −7.4..+5.5 V；VDDA 由 VREFINT 求出，未校准，误差约几个百分点。悬空的 Clip 读约 2.5 V。temp=1 的临时开关会把该 Clip 短时接到 BUS 的几 nF 电容上。
- 命令同步执行，最长约 window_ms + 40 ms；主机对 MEAS 不重发，超时取 0.5 s + window_ms。

### SCAN 与 SW SNAP

- `scan` 能力提供 `SCAN nonce clip...`。nonce 是 uint32，Clip 非重复，按请求顺序返回
  `SCAN nonce values=mv:temp,mv:temp,...`。需 ARMED 且无暂存事务。Mini 每点使用短稳定时间，
  仅用于初步定位。需要核对电压限值、极性和边界时使用原有 `MEAS`。每点测量后撤掉临时通路，
  逐点检查租约。失败时返回错误，Host 不自动重发。
- `snap` 能力提供 `SW SNAP`。一次返回 epoch、crc、state 和完整影子的稀疏表示。
  `sparse=-` 表示全零，否则按字节偏移升序，每条由 3 个小写十六进制偏移字符与 2 个小写十六进制
  数据字符组成，省略零字节。Host 重建全部位图和 tag 并核对 CRC。若帧装不下，板返回
  `SNAP_TOO_LARGE`，Host 使用 `SW STATUS / TAGS / STATUS`。

## 状态、会话、时间与故障

启动：SAFE、空影子、epoch=0、LED 全零、无事务/缓存/HELLO，默认租约为 0。boot 是八位小写 hex。Python 的 `seed=0` 默认配合 `random.Random(seed).getrandbits(32)`；同 seed 的完整重启序列可重现。每次重启生成新值，时间从该次启动重新计算。C 自行产生 boot，向量将它视为易变字段。`reset_cause` 初始可注入 `por/iwdg/sw`。iwdg 启动锁存 WDT_RESET；活跃 HW 源在重启后仍锁存 HW_FAULT。

| 状态 | 命令权限 |
| --- | --- |
| SAFE | JF1 LED、HELLO/INFO/PING、SW STATUS/TAGS/ALLOPEN、FAULT、TXN QUERY、CFG GET、SELFTEST 0；1/2 始终 UNSUPPORTED |
| ARMED | 以上 + LEASE、LED BATCH、MEAS、TXN BEGIN；没有暂存时 ADD/COMMIT 为 TXN_UNKNOWN，ABORT 可建立 ABORTED 结果 |
| STAGING | 以上只读/安全命令、HELLO、PING、LEASE、TXN ADD/COMMIT/ABORT/QUERY；LED BATCH / SELFTEST 0 / MEAS 为 BUSY；不同 id BEGIN 为 BUSY |
| COMMITTING | 仅内部同步过渡，不接受流水线，不向客户端暴露 |

本实现按 §3.3 的“任意状态”允许只读命令，按“HELLO 后”允许 STAGING 续租；§4.4 的 STAGING 简表不是排除这些读操作/续租的完整白名单。SAFE 中 LEASE、LED BATCH 和新切换请求返回 SAFE_MODE；历史 COMMIT/ABORT 的结果重放不执行开关，可在 SAFE 查询或重放。CFG SET 始终 UNSUPPORTED。未知子命令也 UNSUPPORTED。

HELLO 检查通过后中止未决事务并记 ABORTED，开启新会话，保留连接、epoch、租约设置和本次 boot 的最近结果。故障为 0 则进入 ARMED，否则 SAFE。**回复是 HELLO 之后的状态**，与架构方案 §3.4 示例中的 SAFE 不同。FAULT CLEAR 只清锁存位，不自动 arm；还需新的 HELLO。ALLOPEN 始终全断、中止事务、epoch+1、进入 SAFE；不清故障。每次成功 COMMIT 或 ALLOPEN 都增加 epoch，包括空 COMMIT 和重复 ALLOPEN；重放 COMMIT 不增加 epoch。这里“幂等”指开关/LED 效果；ALLOPEN 的 epoch 仍逐次增加。

`LEASE ms` 接受 0..600000，0 表示永久保持（D2）；非零使用最近成功接受 JF2 请求的时间。**所有成功 JF2 请求**（包括只读、查询、重放）刷新计时，ERR、坏帧、JF1 不刷新。达到 `now-last >= ms` 即到期，先全断/清 tag、中止事务、epoch+1、SAFE，再处理当前请求，锁存 LEASE_EXPIRED。在 SAFE 不重复触发到期；新的 HELLO arm 后重新计时。被动 UART 在 LEASE 0 时无法检测拔线。Mock 在请求、readline、advance_ms 时检查，单独读取 Python 属性不推进时钟。clock 返回毫秒，可为浮点；uptime 输出向下取整的毫秒。

| bit | 名称 | 行为 |
| --- | --- | --- |
| 0x1 | LEASE_EXPIRED | 租约到期锁存 |
| 0x2 | COMMIT_INTERRUPTED | 注入提交中断锁存 |
| 0x4 | HW_FAULT | 活跃的 hw 源不能清除 |
| 0x8 | POWER | 保留，无硬件 |
| 0x10 | OVERCURRENT | 保留，无硬件 |
| 0x20 | WDT_RESET | iwdg 重启锁存 |

任何故障均全断并进入 SAFE。非零掩码在下个响应尾部携带 `f=<hex>`；FAULT GET/CLEAR 自身始终含 f（包括 f=0），不会重复添加。FAULT CLEAR 清掉没有活跃源的锁存位；hw 源尚在时保留 0x4。caps 为 `led,sw,txn,lease`，板级钩子提供测量时追加 `meas`（JumperFree mini）；永不含 overcurrent/probe。

## 命令与规范应答

以下均省略 `JF2 ` 和终止 LF；成功一律加 `OK `，非零故障按上节附 f。字段顺序也是线上顺序。

| 请求 | OK 后的内容 |
| --- | --- |
| `HELLO 2 nonce` | `HELLO fw=0.1.0 proto=2 caps=led,sw,txn,lease chips=2 board=v01 boot=<8hex> epoch=<n> state=<s> reset=<cause> nonce=<原样>` |
| `INFO` | `INFO` + HELLO 相同的 fw..reset 字段 + `brightness_cap=64 lease_default_ms=0 max_ops=256`（无 nonce） |
| `PING seq` | `PING seq up=<ms>` |
| `LEASE ms` | `LEASE ms` |
| `TXN BEGIN id base_epoch n_ops` | `TXN BEGIN id` |
| `TXN ADD id seq tok...` | `TXN ADD id seq` |
| `TXN COMMIT id n_frames crc` | `TXN COMMIT id epoch=<n> crc=<新影子8hex> opened=<断数量> closed=<通数量>`，历史重放附 `replayed=1` |
| `TXN ABORT id` | `TXN ABORT id` |
| `TXN QUERY id` | `TXN QUERY id result=OPEN/COMMITTED/ABORTED/UNKNOWN`；COMMITTED 再附原 epoch/crc/opened/closed |
| `SW STATUS` | `SW STATUS epoch=<n> crc=<8hex> c0=<32hex> c1=<32hex> state=<s>` |
| `SW TAGS` | `SW TAGS t0=<64hex> t1=<64hex>` |
| `SW ALLOPEN` | `SW ALLOPEN` |
| `LED BATCH n clip:rrggbb...` | `LED BATCH n` |
| `FAULT GET/CLEAR` | `FAULT GET/CLEAR f=<hex>` |
| `SELFTEST 0` | `SELFTEST 0 result=pass` |
| `CFG GET key` | `CFG GET key value=<十进制值>` |
| `MEAS clip window_ms` | `MEAS clip mv=<int> min=<int> max=<int> n=<n> bus=<x> temp=<0\|1>`（仅 caps 含 meas 的板，见 [MEAS](#meas-测量-clip-电压)） |

nonce 为 1..8 个 hex 字符，大小写原样回显；proto 非 2 返回 UNSUPPORTED。SELFTEST 1/2 固定返回 UNSUPPORTED（D5/A5），其他 level 返回 BAD_ARG。CFG key 只支持 brightness_cap=64、lease_default_ms=0、max_ops=256；未知 key 返回 BAD_ARG。brightness_cap 只是初始配置值，Mock 保存原始 RGB，不模拟功耗、亮度限制或故障覆盖层，JF1 原始 RGB 行为不变。

LED n=0..16，必须与更新个数完全一致，clip=0..15 且不重复，RGB 恰好六个 hex 字符（接受大小写）。先验证全部再写入，任何错误都不改变 LED。n=0 合法空更新。JF2 操作 token 坐标越界/格式错误为 BAD_ARG，普通 uint 格式错误为 BAD_FRAME。

## 事务、校验优先级与执行

id、seq、base_epoch、n_ops、n_frames 为 uint32。主机在会话中使用单调 id，不复用已完成 id。设备暂存上限 256 操作；n_ops 可为 0。最近 **四个完成结果**按完成顺序保存（COMMITTED 与 ABORTED 共用容量），直到重启；OPEN 单独存放。反复 ABORT 同一 id 把其结果移到最新，不额外占位。被淘汰的 id QUERY 为 UNKNOWN。

BEGIN：先检查容量，再处理已有事务（同 id、相同 base/count 幂等；同 id 内容改变 TXN_SEQ_CONFLICT；不同 id BUSY），再拒绝缓存中完成的 id（TXN_UNKNOWN），最后比较 epoch。ADD 至少一个 token；验证所有 token，然后校验 seq。seq 从 0 连续；已有 seq 内容完全相同则成功，否则 TXN_SEQ_CONFLICT；跳号 TXN_SEQ_GAP；接受后累计超过 256 为 TXN_TOO_LARGE。ADD 不修改影子。声明 n_ops 与实际总数是否相等留到 COMMIT 检查。

COMMIT 首先处理历史成功结果重放（忽略本次合法形状的 n_frames/crc，不执行），否则要求 ARMED/STAGING 会话及匹配的 OPEN id。检查 CRC 格式八 hex，再检查 base_epoch，然后一次比较 n_frames、实际操作数与声明数、操作 CRC；任一不符 TXN_CRC。校验失败保留事务以便查询/中止，epoch/影子不变。

把全部 breaks 按原有相对顺序应用于副本，再把全部 makes 按原有相对顺序应用；break 必须原为通、make 必须该时点为断，否则 BAD_ARG。这允许同一交叉点先断后通以改 tag，但禁止同一阶段重复操作。输入在帧内 make 排在 break 前也不改变执行顺序。

在完整 target 上重建 `x_owner[(chip,x)]` 和共享的 `y_owner[y]`，每个闭合交叉点两端都只能属于同一个 tag；任一冲突 SAFETY_SHORT，影子不变。相同 tag 可以共享线。不试图识别主机谎报 tag 或用户外接电源短接。通过后进入内部 COMMITTING，先执行全部断，再全部通；`execution_log` 记录规范 token 的真实 BBM 次序，仅保留最近一次成功提交的记录。模型不模拟 1ms 电气间隔。成功后替换影子、epoch+1、ARMED，缓存成功结果。

注入的下一次提交中断只在所有校验通过后消费：即使原影子有连接也清零，epoch+1、SAFE、结果记 ABORTED，返回 COMMIT_INTERRUPTED 并锁存 0x2。失败校验不消费注入。ABORT 仅丢弃匹配暂存，影子/epoch 不变，恢复 ARMED；无此 OPEN id 时建立 ABORTED 结果（需要已 arm，或重放已有 ABORTED）；不能中止已经 COMMITTED 的 id，返回 TXN_UNKNOWN。HELLO、ALLOPEN、故障、到期把当前 OPEN 记 ABORTED。

通用错误优先级：帧/ASCII/数量/uint → 命令与权限 → 具体参数/事务 → 目标合法性 → 安全检查 → 执行。未知命令为 UNSUPPORTED。固定向量保存所有覆盖到的完整英文消息；其余实现中的固定消息如下，C 应照抄，不能翻译线上消息：

| CODE | message（按触发原因） |
| --- | --- |
| BAD_FRAME | `expected LF frame of at most 512 bytes` / `expected printable ASCII and single spaces` / `invalid JF2 prefix or command` / `incorrect argument count` / `missing subcommand` / `expected canonical unsigned integer` |
| BAD_ARG | `integer exceeds uint32` / `invalid nonce` / `invalid switch operation` / `lease exceeds 600000 ms` / `invalid selftest level` / `unknown configuration key` / `invalid LED count` / `invalid LED update` / `duplicate LED clip` / `CRC requires eight hex digits` / `break requires closed point; make requires open point` |
| UNSUPPORTED | `unsupported protocol` / `no sensing hardware` / `no maintenance mode` / `unknown command` |
| SAFE_MODE | `HELLO required without faults` |
| BUSY | `transaction open` / `another transaction open` |
| TXN_UNKNOWN | `transaction already committed` / `transaction id already finished` / `transaction not open` |
| TXN_SEQ_CONFLICT | `BEGIN content changed` / `ADD content changed` |
| TXN_SEQ_GAP | `expected next sequence` |
| TXN_TOO_LARGE | `max_ops is 256` |
| TXN_CRC | `frame count operation count or CRC differs` |
| EPOCH_MISMATCH | `base epoch differs` |
| SAFETY_SHORT | `line has different tags` |
| COMMIT_INTERRUPTED | `commit interrupted all open` |

SAFE 下拒绝命令不修改影子；所有校验错误均不执行开关。模型没有 POWER / OVERCURRENT / INTERNAL 的人为触发接口。

## 主机 session 与故障注入

`Jf2Session(transport, clock=time.monotonic, frame_timeout=0.3, retries=2)`；clock 返回秒。`request(tokens, n_ops=None)` 用锁保证一个未决请求；成功 BEGIN 自动记 n_ops，直接 COMMIT 可显式传 0..256 的 n_ops。主机只保留当前 OPEN 事务的计数；成功 COMMIT（含 QUERY 恢复）、ABORT、HELLO、ALLOPEN 和 close 清理相应记录，COMMIT 恢复的 QUERY 确认 ABORTED 也清理；校验失败或结果仍 OPEN/未知时保留。已完成事务的 COMMIT 重放须显式传 n_ops，设备的四条结果缓存不变。每次发送（包括重试和 QUERY）前调用可选 reset_input。默认最多三次同字节发送，只在 TIMEOUT 重试。

采用 JF2 专用扩展 `SerialTransport.readline_until(deadline, clock=..., max_len=512)`：轮询 pyserial `in_waiting`，读出已到达的字节（每次不超过剩余长度），无字节时睡 1 ms；遇到 LF、超过 `max_len`（mini 为 1024）或截止即返回，返回值可含 LF 之后的字节，由会话逐行组帧。它**不改写** pyserial 的 timeout：Windows 上每次改 timeout 都会重配串口并丢字节（JumperFree mini 实测撕裂应答）。连续到达的非 LF 字节不能重新开始总计时。JF2 会话传入同一个注入 clock。reset_input 调 pyserial.reset_input_buffer；JF1 的 SerialTransport.readline、HostSession 和 MockTransport JF1 路径保持冻结。其他 Transport 可实现同一 deadline 扩展；回退 readline 的实现必须自行保证有界返回，会话无法中断任意阻塞的第三方调用。

每次尝试从发送前计算总 deadline；本次尝试内累积分片（空读不清空），到 LF 后只解析一次，最大 512 字节含 LF。超长行按 BAD_FRAME 丢弃，并持续丢到该行 LF 才重新同步，不能把其中形似正确回复的后缀当新帧；其他坏行同样在完整 LF 边界后恢复。重试从清输入后的空组帧状态开始；若 Transport 没有 reset_input，则跨尝试/请求保留尚未同步的状态，旧行的剩余部分必须先丢到 LF。丢弃坏行、JF1、不同 cmd、id、seq、PING/LEASE/SELFTEST 参数、CFG key、LED count 和 HELLO nonce 的回复，持续读到截止。到点包括迟到的正确回复也 TIMEOUT。ERR 帧无 cmd/id（协议本身限制），不能做关联；清输入后收到的合法 JF2 ERR 直接 DEVICE_ERROR。输出来回无流水线/异步事件。短写为 SHORT_WRITE，OSError 为 TRANSPORT_ERROR，关闭后为 SESSION_CLOSED；close 幂等。

COMMIT deadline 为 `1 + 0.005*n_ops` 秒，仅发送一次；TIMEOUT 后发送 TXN QUERY（查询也按普通超时/重试）。COMMITTED 且信息完整时构造 TXN COMMIT 成功响应，保留返回字段并加 replayed=1；ABORTED/OPEN/UNKNOWN/未知状态/信息缺失抛 COMMIT_UNRESOLVED，details.state_changed="unknown"。ABORTED 只确认事务已结束；提交中断、租约到期或硬件故障都可能已全断原有连接，无法据此断言影子未变。QUERY 自身超时、设备错误或断连也带 state_changed="unknown"，设备原码仍保留。

MockDevice 的 Python 注入 API：`advance_ms(n)` 增加非负整数时间偏移并立即检查到期；`fault("hw")` 使源活跃、全断/epoch+1/锁存；`fault_source_gone("hw")` 只移除源，不清锁存；`reboot("por"|"iwdg"|"sw")` 清会话、输入输出、LED、影子、epoch 和历史，但保留 hw 源；`interrupt_next_commit()` 标记下一次通过校验的 COMMIT 中断。`directive(name,args)` 对接共享向量，白名单与 C harness 约定见 [向量说明](README.md)。`reset_input()` 只清待收应答，不改变设备状态或未完成请求的接收字节。
