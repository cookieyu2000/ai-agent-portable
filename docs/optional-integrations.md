# Hallmark、Graphify 與 Codync 的獨立安裝

**Hallmark 已納入預設完整安裝**：`install-codex.sh`／`install-claude.sh` 各安裝
445 個 portable skills，包含 NVIDIA 417 與通用基線 28；Hallmark 是其中 1 個。
`install-all.sh` 會替兩個 agent 各安裝一份，`--without-nvidia` 也包含 Hallmark。
本頁保留獨立入口供舊環境補裝；已安裝相同內容的 Hallmark copy 可直接重跑。
**Graphify 也納入完整安裝**（不計入 skill 數量），加 `--without-graphify` 可略過；
`--nvidia-profile` 不影響 Graphify。只裝 Graphify 或補裝時使用下方的獨立入口。
**Codync 仍是選配的獨立執行工具**，不計入 skill 數量，也不會隨完整安裝下載或啟動。

| 套件 | 固定版本 | 安裝結果 | 下一步 |
|---|---|---|---|
| Hallmark | 2.0.0，固定 Git SHA | 預設完整安裝包含；亦可獨立複製完整 skill、references、scripts 與授權到選定 agent | [設計與瀏覽器驗證](hallmark.md) |
| Graphify | 0.9.127，固定 Git SHA | 預設完整安裝包含；在獨立 Python 環境安裝 CLI，將各平台的 skill 與 references 安裝到選定 agent | [建立與查詢圖譜](#graphify) |
| Codync | 2.43.1，固定 release 與 SHA256 | 將 host binary 與授權放到獨立版本目錄 | [手機配對、進度與排程](codync.md) |

來源、版本、平台與下載 checksum 由
[optional-sources.json](../manifests/optional-sources.json) 管理。
這份共用 manifest 保留原檔名；Hallmark 的固定 commit 為
`407fa689f4a276f2fd389208d271d0fef08f5058`，不因納入預設安裝而改用浮動來源。
安裝器不呼叫上游安裝腳本，不啟動背景服務、不配對手機，也不設定 agent 登入、
排程、hooks 或自動更新。這些步驟由各工作主機依 Codync 指南明確啟用。

## Linux／WSL／macOS

需要 Python 3.10+、Git 與下載來源所需的網路；Python 可透過 `PYTHON_COMMAND`
指定，例如 `PYTHON_COMMAND=python`。從 repository 根目錄執行：

```bash
# 完整安裝後只需加裝 Codync：先預覽，不連網、不建立檔案
./install-optional.sh --package codync --target codex --dry-run

# 安裝 Codync host，不啟動服務
./install-optional.sh --package codync --target codex --apply
```

舊環境只需補裝 Hallmark：

```bash
./install-optional.sh --package hallmark --target codex --dry-run
./install-optional.sh --package hallmark --target codex --apply
```

`--package all` 會安裝表中的三個套件，需要一個符合 Graphify 要求的 Python。
Hallmark 和 Graphify 依 `--target codex|claude|both` 安裝技能。Graphify CLI 和 Codync host 各自共用一份。

## Graphify

準備 Git 與包含 `venv`、`ensurepip` 的 Python 3.11.5 至 3.14。安裝器會以固定 commit 建置
`graphifyy`，由 pip 在獨立環境解析依賴。預設沿用執行安裝器的 Python，系統預設版本較舊時
可指定另一個直譯器。下例使用 `python3.13`；完整安裝使用相同的 `--graphify-python` 旗標。

```bash
./install-optional.sh --package graphify --target both --graphify-python python3.13 --dry-run
./install-optional.sh --package graphify --target both --graphify-python python3.13 --apply
graphify --version
```

初次安裝會抓取固定來源。已有相同 commit 的乾淨 checkout 時，可在預覽與安裝指令加上
`--graphify-source ../graphify`。CLI 預設放在 `~/.local/bin`，請讓啟動 agent 的環境能從
`PATH` 找到它，或以 `--bin-dir` 指向既有的使用者命令目錄。

上游 skill 的 Step 1 會先用 `uv tool run --from graphifyy` 找 Python（取 PyPI 最新版），
找不到時還會自行安裝。因此安裝器會在 Claude Code、Codex 與 Windows 三個版本的 Step 1
選定直譯器處，插入一段以 `# >>> ai-agent-portable` 標記的程式：先使用固定版本 venv 的
直譯器；venv 不存在或無法匯入 `graphify` 時，才照上游流程（uv、`graphify` 指令、`python3`）
繼續。這是對上游 `SKILL.md` 唯一的修改。舊版安裝器裝過、內容未改動的 Graphify skill，
重跑 `--apply` 會就地換成這個版本並保留 `SKILL.md.bak`；內容被改過的仍會停止。

venv 的 pip 會用來解析 Graphify 的依賴，所以建立或重用 venv 時，安裝器會先確保 pip 不低於
manifest 的 `pip_minimum`，已達標的 pip 不會變動。目前為 26.2：2026-12 查詢 OSV 時，
pip 25.0.1 的 12 筆 advisories 最晚在 26.2 修正。安裝時採用的 commit 可在
[來源 manifest](../manifests/optional-sources.json) 查到。

開啟新的 Claude Code 工作階段，輸入 `/graphify .`；Codex 輸入 `$graphify .`。
Graphify 會在專案產生 `graphify-out/`。純程式碼可直接在專案目錄離線驗證，例如：

```bash
graphify extract . --code-only --no-cluster
graphify callers my_function   # 換成專案中被呼叫的函式名稱
```

這個入口提供 CLI、平台專用技能與授權檔。需要個別專案的 hooks 或 MCP 時，可參閱
[該版本的上游說明](https://github.com/Graphify-Labs/graphify/blob/da1245e367935c31d41d6ec99d9d9b6f6f213134/README.md#install)。

## Windows PowerShell

Windows Git Bash 的完整安裝已包含 Hallmark。原生 PowerShell 的 NVIDIA-only
入口仍只安裝 417 個 NVIDIA skills；要補 Hallmark，準備 Python 3.10+ 與 Git 後執行：

```powershell
.\install-optional.ps1 -Package Hallmark -Target Codex
.\install-optional.ps1 -Package Hallmark -Target Codex -Apply
```

要同時裝到兩個 agent，使用 `-Target Both`。
Graphify 使用同一個 PowerShell 入口，有需要時以 `-GraphifyPython` 指定符合版本的 `python.exe`。

```powershell
.\install-optional.ps1 -Package Graphify -Target Both
.\install-optional.ps1 -Package Graphify -Target Both -Apply
```

Windows 原生 skill 同樣會先使用固定版本 venv 的 `Scripts\python.exe`，不需要另外調整
`PATH`。

Codync 2.43.1 的獨立 host release 只有 Linux／macOS，Windows host 隨上游桌面版
發佈。因此原生 Windows 選 `Codync` 或 `All` 會在安裝前拒絕，不會只完成一半；
請使用 [Codync 官方桌面版](https://github.com/leepokai/Codync/releases/tag/v2.43.1)，
或在執行 agents 的 WSL 內使用上面的 Bash 流程。Windows 與 WSL 是分開的環境。

## 路徑與重跑

| 內容 | 預設位置 |
|---|---|
| 固定來源 checkout | `~/src/ai-agent-sources/<package>-<完整 SHA>/` |
| Codex Hallmark | `<CODEX_HOME>/skills/hallmark/`，未設定時用 `~/.codex/` |
| Claude Hallmark | `<CLAUDE_CONFIG_DIR>/skills/hallmark/`，未設定時用 `~/.claude/` |
| Graphify skill | `<CODEX_HOME>/skills/graphify/` 或 `<CLAUDE_CONFIG_DIR>/skills/graphify/` |
| Graphify venv | `~/.local/share/ai-agent-portable/runtimes/graphify/<完整 SHA>/` |
| Graphify CLI | `~/.local/bin/graphify`（Windows 為 `graphify.exe`） |
| Codync binary | `~/.local/share/ai-agent-portable/runtimes/codync/2.43.1/codync-host` |
| Codync 啟用後的私人資料 | 由 Codync 管理，通常在 `~/.codync/`；不放入此 repository |

可用 `--source-root`／`--runtime-root`／`--codex-home`／`--claude-home`
自訂絕對路徑；來源也接受 `AI_AGENT_SOURCE_ROOT`。
PowerShell 對應 `-SourceRoot`／`-RuntimeRoot`／`-CodexHome`／`-ClaudeHome`。

沒有 `--apply`／`-Apply` 一律只預覽。相同內容可重跑；不同內容、symlink
或被修改的來源會停止，不覆寫現有 skill／runtime。例外只有兩個：舊版安裝器裝的、
未改動的 Graphify skill 會就地更新；Graphify venv 的 pip 低於 `pip_minimum` 時會升級。來源與下載在 repository 外，
來源 checkout 和 runtime 版本目錄應保留；Codync 服務啟用後會使用該 binary 路徑。
更新版本時先檢視上游差異，再修改固定 manifest，依指南遷移服務；不直接
`git pull` 或覆蓋舊版本。

## 其他先前評估的項目

HyperFrames 和 ai-memory 仍在候選清單中。

各套件的來源與授權見 [THIRD_PARTY.md](../THIRD_PARTY.md)。
