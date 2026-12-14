# Adobe-Genuine-Block

屏蔽列表每日自动同步自 [ethanaicode/Adobe-Block-Hosts-List](https://github.com/ethanaicode/Adobe-Block-Hosts-List)（`main/hosts`），并转换为适用于 Clash（Mihomo / Clash Meta）与 Stash 等代理软件的规则集（Rule Providers）文件。

## 自动同步机制

仓库通过 GitHub Actions（[`.github/workflows/sync.yml`](.github/workflows/sync.yml)）自动维护更新：

- **每日定时同步**：每天 `00:17 UTC`（北京时间 `08:17`）自动拉取上游 `hosts` 并更新规则文件（仅在规则内容发生变化时提交）。
- **配置联动更新**：修改 [`wildcards.txt`](wildcards.txt) 或 [`scripts/sync_rules.py`](scripts/sync_rules.py) 并推送到 `main` 分支后自动重新生成规则。
- **手动触发**：可在 GitHub 仓库的 **Actions → Sync Adobe Block Rules → Run workflow** 随时手动触发同步。

## 规则文件列表

| 文件 | `behavior` | 说明 | GitHub Raw | jsDelivr CDN |
| --- | --- | --- | --- | --- |
| [`Adobe-Genuine-Block.yaml`](Adobe-Genuine-Block.yaml) | `domain` | 屏蔽域名规则（经 [`wildcards.txt`](wildcards.txt) 折叠通配符后缀，其余精确匹配） | `https://raw.githubusercontent.com/lemonno2333/Adobe-Genuine-Block/main/Adobe-Genuine-Block.yaml` | `https://cdn.jsdelivr.net/gh/lemonno2333/Adobe-Genuine-Block@main/Adobe-Genuine-Block.yaml` |
| [`Adobe-Genuine-Block-IP.yaml`](Adobe-Genuine-Block-IP.yaml) | `ipcidr` | 上游列表中的屏蔽 IPv4（`/32`）与 IPv6（`/128`）规则 | `https://raw.githubusercontent.com/lemonno2333/Adobe-Genuine-Block/main/Adobe-Genuine-Block-IP.yaml` | `https://cdn.jsdelivr.net/gh/lemonno2333/Adobe-Genuine-Block@main/Adobe-Genuine-Block-IP.yaml` |

## Clash / Stash 配置示例

在配置文件的 `rule-providers` 和 `rules` 中添加以下内容（如果 GitHub Raw 访问较慢，可将 `url` 替换为上表中的 jsDelivr CDN 地址）：

```yaml
rule-providers:
  adobe-block-domain:
    type: http
    behavior: domain
    format: yaml
    url: "https://cdn.jsdelivr.net/gh/lemonno2333/Adobe-Genuine-Block@main/Adobe-Genuine-Block.yaml"
    path: ./ruleset/adobe-block-domain.yaml
    interval: 86400

  adobe-block-ip:
    type: http
    behavior: ipcidr
    format: yaml
    url: "https://cdn.jsdelivr.net/gh/lemonno2333/Adobe-Genuine-Block@main/Adobe-Genuine-Block-IP.yaml"
    path: ./ruleset/adobe-block-ip.yaml
    interval: 86400

rules:
  - RULE-SET,adobe-block-domain,REJECT
  - RULE-SET,adobe-block-ip,REJECT,no-resolve
```

> 说明：`adobe-block-ip` 建议附加 `no-resolve` 参数，避免客户端为未命中域名规则的普通域名额外触发 DNS 解析；仅在目标本身为 IP 或已完成解析时匹配该 IP 规则集。

## 自定义通配符折叠与本地运行

- **自定义通配符**：编辑 [`wildcards.txt`](wildcards.txt)，每行填写一个域名后缀（支持 `#` 注释与空行，支持 `example.com` 或 `+.example.com` 写法）。凡是匹配该后缀的上游域名都会折叠为单条 `'+.<domain>'` 规则。
  - **注意**：请勿在 [`wildcards.txt`](wildcards.txt) 中添加 `adobe.com`，否则会误杀 Adobe 官网、Creative Cloud 登录及软件下载等正常服务。
- **本地运行同步与测试**（仅依赖 Python 3 标准库，无需额外安装第三方依赖）：

```bash
# 运行单元测试
python3 -m unittest discover -s tests -v

# 手动从上游拉取并生成规则文件
python3 scripts/sync_rules.py
```
