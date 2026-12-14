# HKUST-Feiyue

由同学共同维护的香港科技大学经历分享站，涵盖升学深造、学术科研、职业发展、交流访学与创新创业五个方向。本仓库（Source）维护全部源码、文章、审核流程与静态构建；生成的 `_site/` 静态产物由 GitHub Actions 发布到 [HKUST-Feiyue.github.io](https://github.com/HKUST-Feiyue/HKUST-Feiyue.github.io)，由 [GitHub Pages](https://hkust-feiyue.github.io/) 直接部署（请勿手动编辑发布仓库，也不要将 `_site/` 提交到本仓库）。

## 功能概览

- **分类与筛选**：按五大方向阅读文章，支持校园、入学年份与学位组合筛选（URL 可分享）。
- **站内搜索**：构建时生成 Pagefind 静态全文索引，覆盖作者、去向、专业／研究方向与正文（联系方式不入索引）。
- **多语言界面**：默认英文，支持英文、繁体中文与简体中文切换（`?lang=en` / `zh` / `zh-CN`）。界面文案由 `data/i18n.json` 维护；投稿人姓名、去向、正文与联系方式始终按原文保存与展示。
- **社区投稿**：前端表单经 Cloudflare Worker + Turnstile 校验后创建公开 GitHub Issue；审核 Team 成员或组织 Owner 以 **Close as completed** 审核后，工作流验证签名并自动写入 `content/community/`。

## 本地开发与测试

需要 Python 3.10+（Windows 可用 `py -3`）；运行 Worker 与浏览器测试另需 Node.js 22+，并先安装开发依赖与浏览器内核（`python -m pip install -r requirements-dev.txt`、`python -m playwright install chromium webkit`）。

```sh
# 启动本地预览（默认 http://127.0.0.1:8765/，首次运行自动准备 .venv/）
python preview.py

# 仅构建并校验静态产物 _site/
python preview.py --build-only

# 运行单元测试、Worker 测试与浏览器测试
python -m unittest discover -s tests
node --test tests/worker.test.mjs
python tests/browser_smoke.py
```

## 构建、发布与安全

- `data/schema.json` 是分类与投稿字段的唯一规则来源；文章标题由 `destination` 生成，正文与元数据说明见 [content/README.md](content/README.md)。
- 推送到 `main` 后，`deploy.yml` 会运行测试、构建 `_site/`，并在静态产物有变化时通过 GitHub App 推送至发布仓库（凭据存于 Actions Variables/Secrets，切勿提交私钥或密钥）。
- 发布仓库的 `README.md` 由 [PUBLISHED_README.md](PUBLISHED_README.md) 自动生成；`build-info.json` 记录对应的 Source 提交与构建运行。
- Worker 部署与安全配置见 [worker/README.md](worker/README.md)。

## 参与共建

欢迎通过网页投稿、在 [Issues](https://github.com/HKUST-Feiyue/HKUST-Feiyue/issues) 反馈问题，或通过 [Pull Requests](https://github.com/HKUST-Feiyue/HKUST-Feiyue/pulls) 参与维护。
