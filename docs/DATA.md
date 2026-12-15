# 数据与题干来源

本目录下的文件均为 COMAP 官方发布件，未经任何修改。

## 来源

| 文件 | 官方 URL |
| --- | --- |
| `2022_MCM_Problem_C.pdf` | https://www.contest.comap.com/undergraduate/contests/mcm/contests/2022/problems/2022_MCM_Problem_C.pdf |
| `data/LBMA-GOLD.csv` | https://www.contest.comap.com/undergraduate/contests/mcm/contests/2022/problems/LBMA-GOLD.csv |
| `data/BCHAIN-MKPRU.csv` | https://www.contest.comap.com/undergraduate/contests/mcm/contests/2022/problems/BCHAIN-MKPRU.csv |

下载时间：2026-12-15。COMAP 旧域名 `www.comap.com` 下已 404，现行地址为 `www.contest.comap.com`。

## 校验值

| 文件 | 字节 | MD5 | SHA256 |
| --- | --- | --- | --- |
| `2022_MCM_Problem_C.pdf` | 489103 | `9352a6a625899cc017ea50b9c60fa312` | `27f48360b7d4e0c1eb76d2bf5182edf4d9cee05431aa4e406115c7d13f74f789` |
| `data/LBMA-GOLD.csv` | 20626 | `86ce4dbb6c1252537eaa0e274b73c6c9` | `15e4f7ad006918d56baa88adaf24b48001b4067913422d5a77a66d2e8af7d91c` |
| `data/BCHAIN-MKPRU.csv` | 32694 | `d68b5e6f9e1fba533f86001f21906916` | `e0442dabb297fc111954ea2a46ab20638db4916c20bedabaa70216c282693715` |

## 结构

| 文件 | 表头 | 数据行 | 首行 | 末行 | 空价格行 |
| --- | --- | --- | --- | --- | --- |
| `LBMA-GOLD.csv` | `Date,USD (PM)` | 1265 | 9/12/16, 1324.6 | 9/10/21, 1794.6 | 10 |
| `BCHAIN-MKPRU.csv` | `Date,Value` | 1826 | 9/11/16, 621.65 | 9/10/21, 46368.69 | 0 |

- 日期格式是 `m/d/yy`，两位年份，解析时必须显式指定，不能依赖系统区域设置。
- 黄金的 10 个空价格行分布在每年 12 月下旬，是 LBMA 圣诞与新年休市，属正常现象。
- 黄金只在欧美交易日有报价；比特币每日都有报价，共 1826 天，无缺口。

## 使用约束

项目中**只允许**使用这两份 CSV 的价格数据。任何补充数据（利率、汇率、新闻情绪等）都必须先写进 `docs/REQUIREMENTS.md` 并经确认，否则视为违反项目规则。

## 关于换行符

官方 CSV 使用 **CRLF** 换行。`.gitattributes` 中已把 `*.csv` 标记为 `-text`，git 不做任何换行符转换，仓库内保存的就是官方原始字节。这样两台机器 clone 下来后，文件的 SHA256 与上表完全一致，可直接用哈希验证数据来源。

如果哪天哈希对不上，先怀疑数据被改过，而不是怀疑脚本有 bug。

## 与另一台机器副本的差异

Mac 上同一份文件末尾没有换行符，本机下载的版本末尾多一个 `\n`，因此字节数各多 1、MD5 不同。逐行内容、首行、末行、空值行位置完全一致，属同一份官方数据。