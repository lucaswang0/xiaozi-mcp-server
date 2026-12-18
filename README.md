# MCP Sample Project | MCP 示例项目

A powerful interface for extending AI capabilities through remote control, calculations, email operations, knowledge search, and more.

一个强大的接口，用于通过远程控制、计算、邮件操作、知识搜索等方式扩展AI能力。

## Overview | 概述

MCP (Model Context Protocol) is a protocol that allows servers to expose tools that can be invoked by language models. Tools enable models to interact with external systems, such as querying databases, calling APIs, or performing computations. Each tool is uniquely identified by a name and includes metadata describing its schema.

MCP（模型上下文协议）是一个允许服务器向语言模型暴露可调用工具的协议。这些工具使模型能够与外部系统交互，例如查询数据库、调用API或执行计算。每个工具都由一个唯一的名称标识，并包含描述其模式的元数据。

## Features | 特性

- 🔌 Bidirectional communication between AI and external tools | AI与外部工具之间的双向通信
- 🔄 Automatic reconnection with exponential backoff | 具有指数退避的自动重连机制
- 📊 Real-time data streaming | 实时数据流传输
- 🛠️ Easy-to-use tool creation interface | 简单易用的工具创建接口
- 🔒 Secure WebSocket communication | 安全的WebSocket通信
- ⚙️ Multiple transport types support (stdio/sse/http) | 支持多种传输类型（stdio/sse/http）

## Quick Start | 快速开始

本机部署用统一脚本启动（自动激活 `../xiaozi_venv` 并注入 `MUSIC_*` 环境变量）：

```bash
cd /opt/xiaozi/mcp-client
./run.sh start     # 拉起音乐 HTTP 服务（2233）与 mcp_pipe.py，均 setsid 后台化
./run.sh status    # 2233 健康检查 + 三个进程 PID
./run.sh restart   # 先 stop 再 start
./run.sh stop      # 先停 mcp_pipe（连带 music MCP 子进程），再停 2233 服务
```

`./run.sh stop` 见上。云端凭据 `MCP_ENDPOINT` 放在仓库根目录的 `.env`（已在 `.gitignore` 中，不入库），`run.sh` 启动时会自动加载；新环境先 `cp .env.example .env`，再把真实 token 填进去。

依赖安装 | Install dependencies:

```bash
. ../xiaozi_venv/bin/activate
pip install -r requirements.txt
```

只验证 MCP 工具链路时，可手工跑单个工具脚本（必须先激活 venv 并加载 `.env`）：

```bash
cp .env.example .env                              # 首次：填入真实 MCP_ENDPOINT
set -a; . ./.env; set +a                          # 让 MCP_ENDPOINT 进入环境
python mcp_pipe.py mcp_tools/calculator_tool.py   # 单个本地工具
python mcp_pipe.py                                # 运行 mcp_config.json 中的全部服务
```

`mcp_pipe.py` 默认从**当前工作目录**读取 `mcp_config.json`，因此必须在仓库根目录执行；`mcp_config.json` 里的工具路径也是相对仓库根目录的（如 `mcp_tools/music_tool.py`）。

## Project Structure | 项目结构

```
mcp-client/
├── mcp_pipe.py                  云端 MCP 网关（上游文件，不改名）
├── mcp_config.json              网关要启动哪些 MCP 工具（相对本目录的路径）
├── run.sh                       统一管理脚本 start/stop/restart/status
├── .env                         MCP_ENDPOINT 凭据（git 忽略，不入库）
├── .env.example                 凭据模板（入库）
├── mcp_tools/                   MCP 工具，一个文件一个工具
│   ├── music_tool.py            ← 复用 services/music-http/music_http_server.py
│   ├── image_search_tool.py
│   └── calculator_tool.py       当前 disabled
├── services/music-http/
│   ├── music_http_server.py     2233 端口的 HTTP 服务（仅标准库）
│   └── README.md                端点、匹配规则、排查
├── logs/                        运行日志（git 忽略）
│   ├── mcp_pipe.log
│   └── music_http.log
├── var/cache/music-http/        转码缓存（git 忽略，上限 3 GB）
├── AGENTS.md                    本机部署状态与改动约束
└── requirements.txt             Python 依赖
```

命名规则：`mcp_tools/*_tool.py` 是云端 agent 调用的 MCP 工具（stdio 子进程）；`services/*/*_server.py` 是监听端口的 HTTP 服务；运行期产物只放 `logs/` 与 `var/`。

- `mcp_pipe.py`: Main communication pipe that handles WebSocket connections and process management | 处理WebSocket连接和进程管理的主通信管道
- `mcp_config.json`: Declares the MCP servers started by `mcp_pipe.py` | 声明 `mcp_pipe.py` 启动的 MCP 服务（`disabled: true` 的条目不启动）
- `run.sh`: Management script — `start`/`stop`/`restart`/`status` for the music HTTP service and `mcp_pipe.py` | 统一管理脚本：对音乐 HTTP 服务与 `mcp_pipe.py` 执行 start/stop/restart/status
- `mcp_tools/*_tool.py`: MCP tools exposed to the cloud agent — `music_tool.py` (resolves a song name to an HTTP URL), `image_search_tool.py` (returns a 320x320 JPEG URL the device downloads), `calculator_tool.py` (example, disabled) | 暴露给云端 agent 的 MCP 工具：`music_tool.py`（歌名→音频 URL）、`image_search_tool.py`（关键词→设备可下载的小图 URL）、`calculator_tool.py`（示例，已禁用）
- `services/music-http/music_http_server.py`: Standalone music HTTP service on port 2233 (song lookup + audio streaming + LRC) | 独立的音乐 HTTP 服务，监听 2233：搜歌、音频流与歌词
- `services/music-http/README.md`: Endpoints, matching rules and troubleshooting for that service | 该服务的端点、匹配规则与排查说明
- `logs/`: Runtime logs (`mcp_pipe.log`, `music_http.log`), git-ignored | 运行日志，不入库
- `var/cache/music-http/`: Transcode cache (3 GB cap), git-ignored | 转码缓存，上限 3 GB，不入库
- `AGENTS.md`: Actual deployment state on this machine — running processes, restart steps, constraints | 本机实际部署状态：运行进程、重启方式、改动约束
- `requirements.txt`: Project dependencies | 项目依赖

> 本机的实际部署拓扑、运行进程、重启方式与改动约束见 [AGENTS.md](./AGENTS.md)。
> 本文档描述的是上游仓库的通用用法，与本机结构不一致时以 `AGENTS.md` 为准。

## Config-driven Servers | 通过配置驱动的服务

编辑 `mcp_config.json` 文件来配置服务器列表（也可设置 `MCP_CONFIG` 环境变量指向其他配置文件）。

配置说明：
- 无参数时启动所有配置的服务（自动跳过 `disabled: true` 的条目）
- 有参数时运行单个本地脚本文件
- `type=stdio` 直接启动；`type=sse/http` 通过 `python -m mcp_proxy` 代理

## Creating Your Own MCP Tools | 创建自己的MCP工具

Here's a simple example of creating an MCP tool | 以下是一个创建MCP工具的简单示例:

```python
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("YourToolName")

@mcp.tool()
def your_tool(parameter: str) -> dict:
    """Tool description here"""
    # Your implementation
    return {"success": True, "result": result}

if __name__ == "__main__":
    mcp.run(transport="stdio")
```

## Use Cases | 使用场景

- Mathematical calculations | 数学计算
- Email operations | 邮件操作
- Knowledge base search | 知识库搜索
- Remote device control | 远程设备控制
- Data processing | 数据处理
- Custom tool integration | 自定义工具集成

## Requirements | 环境要求

- Python 3.10+（本机 3.12.3）
- websockets>=15.0.1
- python-dotenv>=1.2.1
- mcp>=1.20.0,<2
- pydantic>=2.12.3
- mcp-proxy>=0.10.0
- fastmcp>=2.13.0.2（`mcp_tools/*_tool.py` 依赖）

## Contributing | 贡献指南

Contributions are welcome! Please feel free to submit a Pull Request.

欢迎贡献代码！请随时提交Pull Request。

## License | 许可证

This project is licensed under the MIT License - see the LICENSE file for details.

本项目采用MIT许可证 - 详情请查看LICENSE文件。

## Acknowledgments | 致谢

- Thanks to all contributors who have helped shape this project | 感谢所有帮助塑造这个项目的贡献者
- Inspired by the need for extensible AI capabilities | 灵感来源于对可扩展AI能力的需求
