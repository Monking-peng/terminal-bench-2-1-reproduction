# 面试官交付方式

> Nop 全量 Job 已真实运行结束：89/89 个 Trial 到达终态，0 个 Reward 1、
> 86 个 Reward 0、3 个未评分 `VerifierTimeoutError`，retries=0。准确说法是
> “86 个明确的 0，加 3 个裁判超时”，不是“89 题全零”。

## 推荐方案

**只发送一个 GitHub Pages 链接：**

<https://monking-peng.github.io/terminal-bench-2-1-reproduction/>

这个页面是面试官的唯一阅读入口，不是第二份事实源。页面中的结果来自仓库内受校验的 JSON；源码、版本锁、研究报告、公开证据和 Release 证据包都回到同一个 GitHub 仓库：

<https://github.com/Monking-peng/terminal-bench-2-1-reproduction>

GitHub 仓库是源码和结果口径的唯一真相源。个人网站只放项目简介和跳转到 Pages 的链接，不复制结果，也不承载另一套证据。这样面试官不会在“个人网站、Pages、代码仓库”之间遇到不同版本。

## GitHub Release 的三个独立资产

最终版本在同一个 GitHub Release 下提供三个可分别下载、分别校验的证据归档：

1. `tb21-public-evidence-<label>.zip`：公开 Demo 证据，支撑 Pages 中展示的结论，并经过审阅和脱敏。
2. `tb21-full-control-results-<label>.zip`：Oracle/Nop 全量控制结果及报告，记录首轮控制实验的原始终态和异常；它是系统健康控制，不是模型成绩。
3. `tb21-control-remediation-<label>.zip`：只收录针对首轮异常的隔离 remediation 证据，用来回答指定异常在独立重跑中是否恢复。

`release-manifest.json` 和 `SHA256SUMS` 记录三个归档各自的文件名与 SHA-256。remediation 是追加证据，绝不覆盖、替换、删除或静默改写首轮结果。复核时必须同时保留并引用首轮全量控制资产和 remediation 资产，不能用后者“洗掉”前者的异常。

## 三种阅读深度

1. **30 秒：**Pages 首屏看结论、单题三对照和声明边界。
2. **3 分钟：**继续看全量 Oracle/Nop 系统控制、Agent 执行链、异常分类和关键发现。
3. **需要复核时：**进入仓库查看源码、版本锁、复现命令、研究报告和脱敏证据；再从 GitHub Release 分别下载公开 Demo、全量控制和隔离 remediation 三个资产，并按 `SHA256SUMS` 校验。

## 建议发送给面试官的话

> 您好，这是我对 Terminal-Bench 2.1 的独立复刻：
>
> https://monking-peng.github.io/terminal-bench-2-1-reproduction/
>
> Pages 是阅读入口，页面先给结论，再下钻到系统架构、源码与研究报告。Oracle 89 题首轮、5 题 remediation 和 Nop 89 题负对照都已真实运行结束。Nop 的结果是 0 个 Reward 1、86 个 Reward 0、3 个未评分 Verifier 超时，不会把异常包装成 0。这些实验验证的是评测系统，不是正式模型分数；真实模型的 89×5 官方规模测评尚未执行。我也明确区分了“独立复刻结果”和“官方排行榜成绩”。

## 为什么不直接发压缩包

压缩包适合保存证据，不适合当入口：它不可在线预览，也无法让面试官先快速判断价值。三个 Release 资产因此只承担“下载、分层复核和哈希校验”的角色；Pages 负责导览，GitHub 仓库负责源码与结果的可追溯性，个人网站只负责引流。
