# Adobe-Genuine-Block

屏蔽列表每日自动同步自 [ethanaicode/Adobe-Block-Hosts-List](https://github.com/ethanaicode/Adobe-Block-Hosts-List)（`main/hosts`），过滤高危误杀与公共基础设施条目后，转换为适用于 Clash（Mihomo / Clash Meta）与 Stash 等代理软件的域名规则集（Rule Provider）文件。

## 自动同步机制

仓库通过 GitHub Actions（[`.github/workflows/sync.yml`](.github/workflows/sync.yml)）自动维护更新：

- **每日定时同步**：每天 `00:17 UTC`（北京时间 `08:17`）自动拉取上游 `hosts` 并更新规则文件（仅在规则内容发生变化时提交）。
- **配置联动更新**：修改 [`wildcards.txt`](wildcards.txt)、[`excludes.txt`](excludes.txt) 或 [`scripts/sync_rules.py`](scripts/sync_rules.py) 并推送到 `main` 分支后自动重新生成规则。
- **手动触发**：可在 GitHub 仓库的 **Actions → Sync Adobe Block Rules → Run workflow** 随时手动触发同步。

## 规则文件

| 文件 | `behavior` | 说明 | GitHub Raw | jsDelivr CDN |
| --- | --- | --- | --- | --- |
| [`Adobe-Genuine-Block.yaml`](Adobe-Genuine-Block.yaml) | `domain` | 屏蔽域名规则（经 [`wildcards.txt`](wildcards.txt) 折叠通配符后缀，并由 [`excludes.txt`](excludes.txt) 过滤高危误杀域名） | `https://raw.githubusercontent.com/lemonno2333/Adobe-Genuine-Block/main/Adobe-Genuine-Block.yaml` | `https://cdn.jsdelivr.net/gh/lemonno2333/Adobe-Genuine-Block@main/Adobe-Genuine-Block.yaml` |

## 防误杀设计

为避免在全局代理环境（Clash / Stash）下误伤正常站点或系统证书校验，同步脚本默认做了两项安全过滤：

1. **高危误杀域名排除**（[`excludes.txt`](excludes.txt)）
   - 过滤共享 CDN 边缘节点：`k.sni.global.fastly.net`（Fastly 全局共享接入）、`a1815.dscr.akamai.net`（Akamai 共享边缘节点）。
   - 过滤公共 CA 证书吊销检查（OCSP / CRL）：`crl.verisign.net`、`ocsp.spo1.verisign.com`、`tss-geotrust-crl.thawte.com`，防止系统或软件校验证书时超时卡顿。
   - 过滤第三方公共监控统计域名：`bam.nr-data.net`（New Relic）。
   - 支持按需增删，支持精确域名（如 `k.sni.global.fastly.net`）或后缀排除（如 `+.example.com`）。
2. **忽略上游共享 IP 条目**
   - 上游 `hosts` 中混杂的 IPv4 地址多为 AWS CloudFront / Akamai 等全网共用的动态或共享边缘 IP，全局代理直接拉黑 IP 极易误杀无关网站；Adobe 验证绝大多数通过域名发起，保留域名规则即可有效拦截。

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

rules:
  - RULE-SET,adobe-block-domain,REJECT
```

## 自定义规则与本地运行

- **自定义通配符折叠**：编辑 [`wildcards.txt`](wildcards.txt)，每行填写一个域名后缀（支持 `#` 注释与空行，支持 `example.com` 或 `+.example.com` 写法）。凡是匹配该后缀的上游域名都会折叠为单条 `'+.<domain>'` 规则。
  - **注意**：请勿在 [`wildcards.txt`](wildcards.txt) 中添加 `adobe.com`，否则会误杀 Adobe 官网、Creative Cloud 登录及软件下载等正常服务。
- **自定义排除名单**：编辑 [`excludes.txt`](excludes.txt)，直接添加需要保留放行的域名或 `+.` 后缀。
- **本地运行同步与测试**（仅依赖 Python 3 标准库，无需额外安装第三方依赖）：

```bash
# 运行单元测试
python3 -m unittest discover -s tests -v

# 手动从上游拉取并生成规则文件
python3 scripts/sync_rules.py
```
