<div align="center">

# 校园食刻 · Campus Food

**单校区校园外卖平台 —— 楼栋级地址 + 饭点波次调度**

Flask + MySQL + 三端 H5 + 运营后台，一套代码跑通「点单 → 支付 → 接单 → 出餐 → 打包 → 配送 → 签收 → 售后」全链路。

![Python](https://img.shields.io/badge/Python-3.9+-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.0.3-000000?logo=flask&logoColor=white)
![MySQL](https://img.shields.io/badge/MySQL-8.0-4479A1?logo=mysql&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
![Tests](https://img.shields.io/badge/tests-passing-brightgreen)

[功能特性](#功能特性) · [快速开始](#快速开始) · [设计要点](#设计要点) · [接口一览](#接口一览) · [Roadmap](#roadmap)

</div>

<table>
  <tr>
    <td align="center"><img src="docs/screenshots/student-home.png" width="400"><br><sub>学生端 · 选餐</sub></td>
    <td align="center"><img src="docs/screenshots/merchant-dashboard.png" width="400"><br><sub>商家端 · 工作台</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/rider-hall.png" width="400"><br><sub>骑手端 · 接单大厅</sub></td>
    <td align="center"><img src="docs/screenshots/admin-dashboard.png" width="400"><br><sub>运营后台 · 数据看板</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/review-form.png" width="400"><br><sub>学生端 · 订单评价</sub></td>
    <td align="center"><img src="docs/screenshots/review-merchant.png" width="400"><br><sub>商家端 · 评价回复</sub></td>
  </tr>
</table>

## 为什么做这个

校园外卖和写字楼外卖不是一回事，搬一套通用外卖系统过去一定会卡在三件事上：

- **地址没法标准化。** 「三食堂旁边那栋」「5 号楼 502 后面那间」这类自由文本，骑手到了楼下还得打电话，一单多花两分钟。
- **饭点订单是脉冲式的。** 12:00 前后十分钟进来全天一半的单，商家出餐跟不上、骑手一单一趟，履约时间直接崩。
- **履约过程不可见。** 谁接的单、出餐没有、骑手到哪了、超时了谁负责，全靠群里喊。

本项目针对这三点做了三件事：把收货地址收敛成「楼栋 → 楼层 → 房间」的枚举组合；出餐后按楼栋自动打包成波次，让骑手一趟送多单；全链路状态机 + 定时任务，让每个环节的时限都有兜底动作。

## 功能特性

### 学生端（H5）

- 学号 + 手机号认证，认证后手机号、学号全程加密存储
- 按楼栋筛选营业中的档口，营业时间、打烊状态实时判断
- 加购、改数量、备注、堂食自提 / 送到房间两种取送方式
- 服务端计价：商品金额、配送费（高峰系数、天气系数）、打包费、优惠，前端不可篡改
- 模拟聚合支付 + 支付回调，异步通知幂等
- 订单时间轴 + 15 秒状态轮询，下单后无需手动刷新
- 取消订单自动退款、超时未接单自动取消、送达后 2 小时内可发起售后
- 签收后可评价：1—5 星 + 标签 + 文字，一单一评；首页与店铺页展示真实评分与评价列表

### 商家端（H5）

- 工作台待接单、待出餐、配送中分栏与红点计数
- 接单 / 拒单，超时未处理自动取消退款
- 出餐标记触发自动打包，同楼栋订单聚合为波次
- 菜品上下架、库存改价
- 日对账与导出
- 顾客评价列表（全部 / 待回复 / 3 星及以下）、星级分布、逐条回复，工作台展示当前评分

### 骑手端（H5）

- 排班报名，仅在班次内、且只推自己负责楼栋的波次
- 接单大厅展示「本楼可接波次」与预估一趟收入
- 批量取餐（一次扫码取多单）、取餐码校验签收
- 转单（超过次数升级人工工单）、收入明细

### 运营后台（PC）

- 数据看板：有效订单、GMV、履约时长、取消率
- 订单监控与人工干预：改派、退款、强制完结
- 调度参数在线调整（爆单系数、波次间隔、单趟上限等）
- 商家入驻审核、学生认证审核、售后工单处理
- 评价治理：全站评价列表、低分筛选、隐藏违规评价（隐藏后不计入商家评分）

## 设计要点

**1. 状态机是唯一入口。** 订单状态只允许通过 `transition()` 流转，非法跃迁直接抛业务异常，避免各处 `status = xxx` 写崩数据。

```
pending_pay → paid → accepted → ready → delivering → signed
                ↘ cancelled / refunded（带取消原因与操作方）
```

**2. 支付幂等靠数据库唯一索引，不靠应用判断。** `payment_log.pay_no` 唯一索引 + 冲突捕获，重复回调返回同一结果（`duplicated: true`），压测连发三次只出一条支付流水。

**3. 库存用条件扣减，不用事务里先查后改。** `UPDATE dish SET stock = stock - :n WHERE id = :id AND stock >= :n`，影响行数为 0 即库存不足，天然避免超卖。

**4. 波次打包是降本的核心。** 商家标记出餐后，系统把同一楼栋、同一时间窗内的订单合并成一个 `delivery_task`，单趟最多 5 单。骑手接的是「一趟」而不是「一单」，单均配送成本随单量下降。

**5. 每条异常分支都有兜底动作。** 这些不是提示文案，是 APScheduler 里真实跑的定时任务：

| 场景 | 规则 | 实现 |
|---|---|---|
| 商家未接单 | 3 分钟提醒、5 分钟自动取消退款 | `job_accept_timeout`（30s 轮询） |
| 无人接单 | 加价 + 超时 10 分钟通知改约自提 | `job_no_rider`（60s 轮询） |
| 出餐积压 | 按楼栋补发波次 | `job_pack_wave`（90s 轮询） |
| 支付重复回调 | 幂等返回，不重复记账 | 唯一索引 + 冲突捕获 |
| 送达争议 | 凭取餐码 + 签收照片，2 小时内判定 | `after_sale` 工单 + 后台处理 |

**6. 敏感字段加密存储。** 手机号、学号用 Fernet 对称加密入库，列表页只渲染尾号，导出与后台查看均走脱敏。

**7. 业务参数不写死在代码里。** 爆单系数、天气系数、波次间隔、单趟上限等 8 个参数存在 `sys_config` 表，运营后台改完即时生效，不用发版。

**8. 评分是聚合出来的，不是存下来的。** 档口评分不落冗余字段，按 `review` 表实时 `AVG` 聚合，且只统计未被运营隐藏的评价。运营点一次「隐藏」，首页、店铺页、商家工作台、后台看板四处同时变化，不存在多处副本对不齐的问题。

## 技术栈

| 层次 | 选型 | 说明 |
|---|---|---|
| Web 框架 | Flask 3.0 | 应用工厂 + Blueprint 分端 |
| ORM | SQLAlchemy 2.0 / Flask-SQLAlchemy 3.1 | 17 张表，条件扣减等关键路径用原生 SQL |
| 数据库 | MySQL 8.0（utf8mb4） | 唯一索引做幂等，索引覆盖订单查询 |
| 定时任务 | APScheduler 3.10 | 三个后台任务，与请求线程隔离 |
| 模板 | Jinja2 服务端渲染 | 无前端构建链，克隆即跑 |
| 前端 | 原生 CSS / JS | 移动端 460px 外壳 + 底部 Tab，后台深色侧栏 |
| 加密 | cryptography（Fernet） | 手机号、学号字段级加密 |

代码规模：Python 18 个文件约 2600 行，模板 31 个约 1800 行，路由与接口合计 70 个。

## 快速开始

### 前置要求

- Python 3.9 及以上
- MySQL 8.0 及以上，已启动服务
- 无需 Node.js，无前端构建步骤

### 1. 获取代码

```bash
git clone https://github.com/fastapiq/Takeout.git
cd Takeout
```

### 2. 安装依赖

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

国内网络可用镜像加速：`pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`

### 3. 创建数据库

```sql
CREATE DATABASE IF NOT EXISTS campus_food
  DEFAULT CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;
```

### 4. 配置连接

```bash
copy .env.example .env    # macOS/Linux 用 cp
```

`.env` 里按需修改数据库地址与密钥，不配置则使用 `config.py` 中的默认值（`root:123456@127.0.0.1:3306/campus_food`）。

### 5. 初始化演示数据

```bash
python seed.py --reset
```

会重建全部表并写入：3 栋宿舍楼、6 个自提点、3 家档口、11 道菜、2 名学生、2 名骑手、18 笔历史订单、11 条历史评价（含标签与部分商家回复），以及一条待处理的售后工单。

> `--reset` 会 **drop 所有表**，请勿在有真实数据的库上执行。

### 6. 启动

```bash
python run.py
```

控制台会打印实际访问地址：

```
服务已启动：http://127.0.0.1:5000
  学生端 /student/   商家端 /merchant/
  骑手端 /rider/     后台   /admin/
```

5000 端口被占用时会自动顺延到 5001、5002……，**以窗口打印的地址为准**。

Windows 用户也可以直接双击 `启动.bat`。

### 演示账号

密码统一 `123456`。

| 角色 | 手机号 | 入口 |
|---|---|---|
| 学生 | 13600000001 | `/student/` |
| 学生（备用） | 13600000002 | `/student/` |
| 商家（一食堂） | 13900000000 | `/merchant/` |
| 商家（麻辣烫） | 13900000001 | `/merchant/` |
| 商家（夜宵档） | 13900000002 | `/merchant/` |
| 骑手 | 13700000000 / 13700000001 | `/rider/` |
| 运营 | 13800000000 | `/admin/` |

## 目录结构

```
campus-food/
├── app/
│   ├── __init__.py            应用工厂：蓝图注册、错误处理、调度器启动
│   ├── models.py              17 张表模型、订单状态字典与流转表
│   ├── utils.py               鉴权装饰器、Fernet 加密、单号生成、模板过滤器
│   ├── jobs.py                APScheduler 定时任务（接单超时/无人接单/波次补发）
│   ├── services/
│   │   ├── order_service.py       计价、下单、支付幂等、状态机、取消退款
│   │   └── dispatch_service.py    接单出餐、波次打包、骑手取送签收转单
│   ├── blueprints/
│   │   ├── auth.py                登录、注册、认证、登出
│   │   ├── student.py             点单、购物车、下单、订单
│   │   ├── merchant.py            工作台、订单处理、菜品、对账
│   │   ├── rider.py               接单大厅、任务、收入、排班
│   │   ├── admin.py               看板、订单监控、调度配置、审核、工单
│   │   └── api.py                 JSON 接口
│   ├── templates/             31 个 Jinja2 页面（含 base 模板与错误页）
│   └── static/                app.css / app.js
├── tests/test_smoke.py        31 项端到端断言
├── seed.py                    演示数据
├── run.py                     启动入口（自动挑选可用端口）
├── config.py                  配置与业务常量
├── requirements.txt
├── 启动.bat                   Windows 一键启动
└── docs/screenshots/          界面截图
```

## 配置项

### 环境变量（`.env`）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DATABASE_URL` | `mysql+pymysql://root:123456@127.0.0.1:3306/campus_food?charset=utf8mb4` | 数据库连接串 |
| `SECRET_KEY` | `campus-food-dev-secret-key` | Session 签名密钥，**生产必须更换** |
| `FIELD_KEY` | 内置演示值 | 手机号/学号加密密钥，必须是 Fernet 的 32 字节 base64 串，**生产必须更换** |
| `PORT` | `5000` | 起始端口，被占用时自动顺延 |

生成新密钥：`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`

> `FIELD_KEY` 一旦更换，已加密的历史数据将无法解密，务必在初始化数据前确定。

### 业务参数（`sys_config`，可在后台在线调整）

| 参数 | 默认值 | 含义 |
|---|---|---|
| `peak_surge` | 1.5 | 爆单时段配送费系数 |
| `bad_weather` | 0 | 恶劣天气预案开关 |
| `weather_rate` | 2.0 | 恶劣天气配送费倍数 |
| `peak_subsidy` | 1.0 | 高峰时段骑手每单补贴（元） |
| `rider_unit_price` | 2.5 | 骑手单均基础收入（元） |
| `task_max_orders` | 5 | 单个波次最大订单数 |
| `wave_interval` | 10 | 波次聚合时间窗（分钟） |
| `auto_cancel_minutes` | 5 | 商家未接单自动取消时长（分钟） |

## 数据库设计

共 17 张表，按职责分四组：

| 分组 | 表 | 说明 |
|---|---|---|
| 基础档案 | `building` `pickup_point` `shop` `shop_building` `dish` | 楼栋、自提点、档口、档口可服务楼栋、菜品库存 |
| 账号体系 | `user` `rider_scope` `rider_shift` | 四类角色账号、骑手负责楼栋、排班 |
| 交易链路 | `order` `order_item` `payment_log` `delivery_task` `after_sale` | 订单主表与明细、支付流水、配送波次、售后工单 |
| 口碑与支撑 | `review` `notification` `sys_config` `operation_log` | 订单评价（一单一评）、站内通知、业务参数、操作审计 |

订单主表 `order` 承载了完整履约轨迹：状态、金额拆项、楼栋楼层房间、取餐码、配送方式、接单/出餐/取餐/签收时间戳、转单次数、取消原因与操作方。

评价表 `review` 的 `order_id` 带唯一索引，从数据库层面兜住「一单一评」；`hidden` 标记运营隐藏的违规内容，评分聚合与用户端展示都会过滤掉它。

## 接口一览

### 页面路由

| 模块 | 路径 | 说明 |
|---|---|---|
| 入口 | `/` `/login` `/register` `/logout` `/certify` | 四端入口与统一登录 |
| 学生 | `/student/` `/student/shop/<id>` `/student/cart` `/student/checkout` `/student/orders` `/student/order/<order_no>` `/student/order/<order_no>/review` `/student/addresses` `/student/profile` | 点单、订单与评价 |
| 商家 | `/merchant/` `/merchant/orders` `/merchant/dishes` `/merchant/reviews` `/merchant/settle` `/merchant/settle/export` | 工作台、评价回复与对账 |
| 骑手 | `/rider/` `/rider/tasks` `/rider/task/<task_no>` `/rider/income` `/rider/shift` | 接单与收入 |
| 后台 | `/admin/` `/admin/orders` `/admin/dispatch` `/admin/merchants` `/admin/certify` `/admin/after-sale` `/admin/reviews` | 运营管理与评价治理 |

### JSON 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/pay/callback` | 模拟聚合支付异步通知，按 `pay_no` 幂等 |
| `POST` | `/api/order/<order_no>/pay` | 学生发起支付 |
| `GET` | `/api/order/<order_no>/status` | 订单状态轮询（前端 15 秒一次） |
| `GET` | `/api/merchant/pending` | 商家待接单计数 |
| `GET` | `/api/rider/tasks` | 骑手可接波次 |

## 测试

```bash
python tests/test_smoke.py
```

46 项断言串起完整链路：登录 → 加购 → 下单（库存预占）→ 支付 → 重复回调幂等 → 商家接单 → 出餐 → 自动打包 → 骑手接单 → 批量取餐 → 取餐码校验（错误码被拒）→ 签收 → 超楼层/超限购拦截 → 后台七页可达 → 调度参数保存 → 人工退款 → 定时任务在无请求上下文下正常运行 → 评价提交/去重/评分聚合/商家回复/后台隐藏。

最后一项专门覆盖定时任务：`log_action` 在后台线程里没有请求上下文，曾因此在每次轮询时抛 `RuntimeError`，现在已加 `has_request_context()` 兜底，并由这条断言守住。

## 已知限制

- 支付为模拟聚合通道，未接入真实微信/支付宝，回调协议按真实规范实现，替换商户号与验签即可
- 三端是 H5，未打包微信小程序、未走平台审核
- 未做峰值压测，8 倍日常流量（约 960 单/小时）下的表现未知
- 认证照片、送达照片、评价晒图以文件名字符串模拟，未接对象存储与真实上传
- 无地图选点与骑手 GPS 轨迹，配送进度以状态与时间戳表达
- 单进程单实例运行，未做多实例部署与分布式锁

## Roadmap

- [x] MVP：学号认证、楼栋地址、点单支付、商家接单、骑手配送、取消退款售后
- [x] R09 评价与商家评分：一单一评、标签与文字、商家回复、后台治理、评分实时聚合
- [ ] V1.1：拼单合并、优惠券、会员卡
- [ ] 真实支付通道接入（微信 JSAPI）与验签
- [ ] 小程序端复用同一套 API
- [ ] 对象存储接入，认证与签收照片落库
- [ ] 峰值压测与多实例部署方案

## 参与贡献

1. Fork 本仓库并新建分支：`git checkout -b feat/your-feature`
2. 提交前请跑一遍 `python tests/test_smoke.py`，保持 46 项全绿
3. 涉及业务规则的改动，请在 PR 描述里说明对应的 PRD 条款或异常分支
4. 提交信息建议 `feat: 新增拼单合并` / `fix: 修复波次超时重复打包`
5. 发起 Pull Request

## License

本项目基于 [MIT License](LICENSE) 开源。

> 这是一个教学与演示性质的项目，支付、短信、实名认证均为模拟实现，**不建议未经改造直接用于生产环境**。若要上线，至少需要完成：真实支付与验签、密钥外置、HTTPS、数据库备份、日志与监控、压测。
