# 分项授权、扣费前预留与结算

任何可能扣点或收费的调用都先核价，试音、试图、失败重试、延长、转写、补镜也要逐笔登记。确认免费且在用户许可范围内的操作可继续。不能因为平台已开通就认定免费。

## 1. 核定范围

复制[空账本](../assets/budget.json)到制作目录。每个项目、计费单位使用独立账本。按用户实际批准的用途建立 `categories`，只保留适用项。每项的 `limit` 是已批上限，`approval` 写可回查的用户授权记录位置和范围。明确拒绝写 `false`，未知写 `null`。一个总额度不能拆成多个同额上限。只有总额度时用一个覆盖获准用途的分项。若同时有总上限和分项上限，顶层另加 `"total":{"limit":"500","approval":"总额授权记录位置"}`，按真实授权替换，脚本按录入顺序核总额及分项，二者均通过才可提交。保留字 `__total__` 不作分项名。新授权另存版本，保留越权记录和原始依据。

金额用非负十进制字符串或整数，不能写浮点数、负数、科学计数、币种符号。先按实际**计费档位、时长、数量与附加费用**算本次最坏消耗，按平台扣费规则向上取足。预估区间取上端。没有可验证的上限时填 `null` 并暂停该调用。

## 2. 执行顺序

1. 由一个记账者按顺序读最新账本。每笔确定唯一 `id`、已批 `category`、用来复核范围及计价的 `purpose` 和本笔上限 `max`。计算同项已付合计 + 在途上限合计 + 下一笔上限。只有授权明确且不超过分项额度才可预留。其他分项的余额不得挪用。
2. 提交工具前，用[预算脚本](../scripts/budget.py)加 `--preflight … --record …` 留存新的账本。核对返回 `PASS` 和 `record` 指向新文件，沿用唯一 id 提交一次。单独 `--preflight` 只预演，不占用余额。多项可以在途，记账本身必须串行，不能从同一旧账本产生多个有效分支。
3. 查询原请求是否完成。尚未结算的条目省略 `actual` 和 `receipt`，整笔上限继续预留。超时、失败、扣款不明时不重复提交。已知计费状态异常可在原条目另存 `actual: null`，核清前暂停新的付费调用。真正需要重试时，先核销原笔，再用新 id 重新预检。
4. 拿到终态回执后，用 `--settle` 为原 id 登记 `actual` 和唯一 `receipt`。确认未扣款或未提交且已取消才可填 `"0"` 并附依据。核销后的余额按实际扣款重算。实际超过预留或授权时，脚本仍会保留真实账目并给出 `FAIL`，立即停止后续扣费并说明原因、超额、受影响交付及可行替代。不得通过重命名、删账或改动既有授权倒填通过。
5. 交付前审最新整账，并与平台账单逐项核对。已付、在途、余额分列。未结算或证据不齐为 `NOT_CHECKED`，违规为 `FAIL`，前者不能正式放行，后者按关键失败处理。复制账本时不要带密钥、临时链接或真实凭据。

## 3. 可复现练习

以下数据为模拟授权。从技能目录运行。先把三段 JSON 分别保存为 `ledger.json`、`request.json`、`receipt.json`。

~~~json
{
  "unit": "points",
  "categories": {
    "voice": {"limit": "400", "approval": "模拟授权 A，含试音"},
    "video": {"limit": "800", "approval": "模拟授权 B，仅画面"}
  },
  "entries": [
    {"id": "test", "category": "voice", "purpose": "5 秒试音", "max": "90.71", "actual": "90.71", "receipt": "bill-1"}
  ]
}
~~~

~~~json
{"id": "take1", "category": "voice", "purpose": "15 秒正式旁白，一次", "max": "272.14"}
~~~

~~~json
{"id": "take1", "actual": "272.14", "receipt": "bill-2"}
~~~

~~~sh
python3 -B scripts/budget.py ledger.json --preflight request.json --record ledger_02.json
python3 -B scripts/budget.py ledger_02.json
python3 -B scripts/budget.py ledger_02.json --settle receipt.json --record ledger_03.json
python3 -B scripts/budget.py ledger_03.json
~~~

第二条会返回 `NOT_CHECKED`，其中已付 90.71、在途 272.14、可用 37.15 点。第三条结算后已付 362.85、在途 0、可用仍为 37.15 点。下面模拟追加 10 秒，保存为 `next.json`。

~~~json
{"id": "take2", "category": "voice", "purpose": "10 秒补录，一次", "max": "181.43"}
~~~

~~~sh
python3 -B scripts/budget.py ledger_03.json --preflight next.json --record ledger_04.json
~~~

预演显示提交后将超出 144.28 点。命令返回 `FAIL`，不写 `ledger_04.json`。画面剩余额度不能代偿。保留可继续的免费工作，向用户合并说明追加范围和上限，或取消该笔。

## 4. 结果边界

导入 `audit(data)` 审整账，`preflight(data, request)` 看预留后的试算，`settle(data, receipt)` 返回含实扣的新账本。预检通过只代表这一笔可预留。整账存在正常在途项时仍待核。退出码 0 为通过，1 为失败或待核，2 为命令、输入读取、核销或文件错误。写账只新建，拒绝覆盖。若写入中断，使用上一个完整版本先核对真实任务状态。

工具只做离线计算与同账本内的请求号、回执号去重。它无法自动核实授权真实性、调用目的、漏记费用、平台费率或自动拦截宿主扣款。宿主必须在付费工具调用之前执行检查并遵守结果。没有脚本时按同一字段手工计算、预留、核销并留证。
