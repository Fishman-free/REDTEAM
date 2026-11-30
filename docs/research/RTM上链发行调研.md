# RTM 上链发行调研：技术路径、成本与监管现实

- 日期：2026-11-30
- 范围：RTM 从自建 Besu QBFT 测试链（chainId 48850）走向公链发行的技术操作、成本门槛与监管约束
- 候选：Hyperliquid（HyperCore HIP-1 / HyperEVM）、Base（以太坊 L2）、Solana、BNB Chain
- 方法：技术部分以官方文档为准；费用数字只写文档原文或本次实测查询结果，其余标"未核实"；监管部分引用法规原文、政府公告与法院文书
- 关联文档：`docs/RTM发币机制设计.md`[41]

## 0. 结论先行

1. "某条公链或某个 DEX 能躲避政府监管"这个前提不成立。监管针对的是发行人、运营者和推广行为，不针对链本身。Hyperliquid 前端运营方 Hyperliquid Corp. 的使用条款自己写明：未获任何司法辖区许可，对美国、加拿大安大略省及受制裁地区的人"严格禁止"使用，还禁止用 VPN 隐藏位置[9]。
2. 对中国大陆居民主导的项目，2017 年七部委公告把代币发行融资定性为"未经批准非法公开融资"[34]。2021 年银发〔2021〕237 号把"代币发行融资"和"虚拟货币之间的兑换业务"列为非法金融活动，并规定境外交易所向境内居民提供服务同样非法[35]。发行放在哪条链上，不影响这两份文件对发行人的适用。
3. 技术上，四条路径都能做到，门槛差别很大。Hyperliquid HIP-1 现货部署要参加 31 小时的 HYPE 荷兰拍卖，底价 500 HYPE[1]。本次实测（2026-11-30 UTC）当前拍卖价约 1294.66 HYPE，按同时查询的 HYPE/USDC 中间价 67.23 折算约 8.7 万美元[8]。Base、BNB Chain、Solana 上部署一个代币合约，链上费用在美元分到几美元的量级[12][20][24]。
4. RTM 的设计（只由攻破事件驱动增发，无固定总量）和 HIP-1 的"创世即定死 maxSupply"不兼容。要上 HyperCore 订单簿，只能走"HyperEVM 铸造 ERC-20，再与 HyperCore 代币关联"的路线[1][5]。
5. 建议：维持 tRTM 为不可转让、无价值的测试积分；对外只做非转让的贡献凭证（SBT）。如果确需可流通代币，前提是境外实体加当地律师意见，且不面向境内居民。本报告不提供任何规避执法、隐藏身份、绕过 KYC 或地理封锁的方法。

## 1. 现状与约束

`docs/RTM发币机制设计.md` 设定的机制是：每次成功攻破平台守卫的 AI 支付智能体，矿工固定获得 1 RTM；没有按时间线性发行，没有预铸和私募；主网 RTM 计划经 RTMBridge 桥到 Base，在 Uniswap 上与 USDC/ETH 双向兑换[41]。

这个设计对选链有三点直接影响：

- **供给不固定**：总量随攻破次数增长，链上代币需要保留铸币权（mint authority），或预留一个大额"系统储备"再按事件释放。
- **源链是私有链**：Besu 链不在任何主流跨链协议的默认支持列表里，桥只能自建，或者选允许自行接入的协议（见第 8 节）。
- **"可兑换 USDC"本身就是监管触发点**：一旦有公开的 RTM/USDC 交易对，RTM 就从测试积分变成了有市场价格的虚拟货币（见第 9 节）。

## 2. 候选链总览

| 维度 | Hyperliquid HyperCore（HIP-1） | HyperEVM | Base | Solana | BNB Chain（BSC） |
|---|---|---|---|---|---|
| 代币形式 | 原生现货代币，固定 maxSupply[1] | 标准 ERC-20，可与 HyperCore 代币关联[5] | ERC-20 或 Base 原生 B20[11] | SPL Token / Token-2022[18][19] | BEP-20（ERC-20 兼容）[23] |
| 部署是否需许可 | 无需许可，但要拍卖竞得部署权[1][4] | 无需许可 | 无需许可 | 无需许可 | 无需许可 |
| 部署主要成本 | 荷兰拍卖 gas，底价 500 HYPE；实测当前约 1294.66 HYPE[1][8] | HYPE gas，具体数值未核实[6] | L2 执行费 + L1 数据费；最低 base fee 0.005 gwei[12] | mint 账户租金约 0.00107 SOL + 5000 lamports/签名[20][21] | 官方称平均 gas 约 0.01 美元[24] |
| 流动性方式 | 链上订单簿；可选 HIP-2 Hyperliquidity 自动做市[2] | Uniswap v2/v3 已部署于 HyperEVM[14] | Uniswap v2/v3/v4[14][17] | 第三方 AMM（未在本报告调研） | Uniswap v2 已部署[14] |
| 适配 RTM 事件增发 | 差：maxSupply 创世固定[1] | 好：ERC-20 可自定义铸币 | 好 | 好：保留 mint authority 即可[18] | 好 |
| 原生"不可转让"能力 | 无 | 需合约自行实现 | 需合约自行实现 | Token-2022 NonTransferable 扩展[22] | 需合约自行实现 |
| 前端运营方地域限制 | 有，见第 9.2 节[9] | 同左 | 各前端各自条款（未逐一核实） | 同左 | 同左 |

## 3. Hyperliquid：HIP-1 现货代币部署

### 3.1 部署参数

HIP-1 是"总量有上限"的同质化代币标准，自带与 USDC 计价的现货订单簿[1]。创世交易需要指定[1]：

| 参数 | 含义 | 约束 |
|---|---|---|
| `name` | ticker，最多 6 个字符，不要求唯一 | — |
| `weiDecimals` | 最小单位换算精度 | 前端检查要求 0–8[3] |
| `szDecimals` | 订单簿最小交易精度 | 0–2，且 `szDecimals + 5 <= weiDecimals`[1][3] |
| `maxSupply` | 最大且初始供给 | 只会因手续费销毁等减少[1] |
| `initialWei` | 创世余额，可给多签金库、桥铸造地址等 | 可选[1] |
| `anchorTokenWei` | 按比例空投给已有 HIP-1 代币持有人 | 持有量须达锚定代币总量的 0.0001%[1] |
| `hyperliquidityInit` | HIP-2 初始化参数 | 见 3.3 |

### 3.2 部署步骤（API）

官方 API 把部署拆成 5 个必选动作，按顺序发送[4]：

```text
1. spotDeploy.registerToken2   { spec: {name, szDecimals, weiDecimals}, maxGas, fullName? }
2. spotDeploy.userGenesis      { token, userAndWei: [[addr, wei]...], existingTokenAndWei, blacklistUsers? }  // 可多次调用
3. spotDeploy.genesis          { token, maxSupply, noHyperliquidity? }
4. spotDeploy.registerSpot     { tokens: [baseIndex, quoteIndex] }
5. spotDeploy.registerHyperliquidity { spot, startPx, orderSz, nOrders, nSeededLevels? }
可选：setDeployerTradingFeeShare / setTokenAnnotation / setDeployerLabel 等
```

要点：

- **只有第 1 步收 gas，也只有这一步有时效**。gas 付清后 ticker 即锁定，后续步骤没有时间限制[1]。
- **部署可能卡死且不退款**。例如 Hyperliquidity 参数与总供给不兼容时会卡住。官方要求先在测试网 `app.hyperliquid-testnet.xyz/deploySpot` 完整演练[1]。
- 所需钱包：一个 EVM 私钥即可同时签 HyperCore 动作和 HyperEVM 交易[10]。资金：足够竞拍的 HYPE；若设置 seeded levels，还需永续账户中可提取的 USDC[2][3]。

### 3.3 Gas 荷兰拍卖

- 拍卖时长 31 小时，价格从 `initial_price` 线性降到 500 HYPE。上一轮流拍时起拍价为 500 HYPE，否则为上一轮成交价的 2 倍[1]。
- 实时状态可通过 info 接口 `spotDeployState` 查询，返回 `gasAuction` 字段[8]。本次查询结果（2026-11-30 07:27 UTC 前后）：

```json
{"gasAuction":{"startTimeSeconds":1795978800,"durationSeconds":111600,
 "startGas":"1828.0051792","currentGas":"1294.65811736","endGas":null}}
```

- 同时查询的 HYPE/USDC 现货中间价为 67.2285。据此，当前拍卖价约合 8.7 万美元，底价 500 HYPE 约合 3.4 万美元。这是一个时点快照，价格随拍卖进度和 HYPE 币价变化。

### 3.4 HIP-2 Hyperliquidity

Hyperliquidity 是链上协议内置的做市策略，没有运营者，目前只支持 USDC 交易对[2]。参数为 `startPx`、`nOrders`、`orderSz`、`nSeededLevels`；价格梯度为每档 ×1.003，每 3 秒至少更新一次，保证 0.3% 价差[2]。

官方前端检查列出的硬约束[3]：

- 至少 10 档订单；Hyperliquidity 份额须大于总供给的 1%；
- 起始价下的市值须低于 1000 万 USDC；
- 终止价下的市值须在 10 亿到 1000 亿 USDC 之间；
- 首单金额至少 1 USDC；总创世余额至少 1 亿 lot。

"终止市值至少 10 亿 USDC"对一个研究项目没有现实意义。桥接型资产通常设置 `noHyperliquidity` 跳过 HIP-2[1]。

### 3.5 交易手续费

HIP-1 代币作为 base 时，手续费默认 100% 归部署者；部署者可下调比例，但只能降不能升，未分配部分销毁[1]。也就是说，部署者会从二级市场交易中持续获得收入。这在监管上会被视为发行人从代币交易中获利（见第 9 节）。

### 3.6 与 RTM 设计的冲突

HIP-1 的 `maxSupply` 在创世时确定[1]。RTM 按攻破事件逐个增发，两者不能直接对上。可行的变通是第 4 节的 HyperEVM 关联方案：把最大供给放在系统地址，再由 HyperEVM 上的 ERC-20 控制实际流通量[1][5]。

## 4. HyperEVM：部署 ERC-20 并关联 HyperCore

### 4.1 网络参数

| 项 | 主网 | 测试网 |
|---|---|---|
| Chain ID | 999 | 998 |
| JSON-RPC | `https://rpc.hyperliquid.xyz/evm` | `https://rpc.hyperliquid-testnet.xyz/evm` |
| Gas 代币 | HYPE（18 位小数） | 同左 |

来源：[6]。HyperEVM 采用 Cancun 硬分叉（无 blob），启用 EIP-1559，base fee 与 priority fee 都销毁[6]。

### 4.2 双区块与大合约部署

HyperEVM 分小区块（1 秒，3M gas 上限）和大区块（1 分钟，30M gas 上限）[7]。LayerZero 文档提示 OFT 合约部署通常超过小区块上限[10]。部署大合约前需要发送 HyperCore 动作切换到大区块[7]：

```json
{"type": "evmUserModify", "usingBigBlocks": true}
```

发送该动作要求地址已是 HyperCore 用户，例如先收到一笔 USDC[7]。

### 4.3 关联（linking）步骤

1. **在 HyperCore 完成 HIP-1 部署**（第 3 节），genesis 时把最大供给（或 `2^64-1`）放入该代币的系统地址，并设置 `noHyperliquidity`[1]。系统地址规则：首字节 `0x20`，其余为代币索引的大端编码，例如索引 200 对应 `0x20000000000000000000000000000000000000c8`[5]。
2. **在 HyperEVM 部署 ERC-20**。关联条件是：一侧系统地址持有另一侧的全部非系统余额[5]。
3. **HyperCore 侧发起关联请求**[5]：

```javascript
{ type: "requestEvmContract", token: <coreTokenIndex>, address: <erc20Address>,
  evmExtraWeiDecimals: <EVM 与 Core 精度差，范围 -2 到 18> }
```

4. **EVM 合约部署者确认**。EOA 部署时，用部署合约所用的 nonce 发送确认；合约（如多签 create2）部署时，在第一个存储槽或 `keccak256("HyperCore deployer")` 槽写入 finalizer 地址[5]：

```javascript
{ type: "finalizeEvmContract", token: <coreTokenIndex>,
  input: {"create": {"nonce": <n>}} | "firstStorageSlot" | "customStorageSlot" }
```

5. **跨侧转账**：EVM→Core 是向系统地址做 ERC-20 转账；Core→EVM 是用 `sendAsset` 发往系统地址，耗 200k gas[5]。

注意：官方说明目前不检查系统地址余额是否足够，也不检查合约是否为合法 ERC-20，关联后的 `transfer` 行为由合约代码决定[5]。官方提供的桥接选项包括 LayerZero、Axelar、Chainlink CCIP、deBridge、Wormhole[1]。

### 4.4 对 RTM 的含义

HyperEVM 上的 ERC-20 可以保留"攻破事件触发铸造"的逻辑。HyperCore 一侧的固定 maxSupply 由系统地址托底，二者通过关联保持一致。这条路线技术上可行，成本仍以 HIP-1 拍卖为主（第 3.3 节）。

## 5. Base：ERC-20 + Uniswap 建池

### 5.1 部署合约

Base 与以太坊 EVM 等价，ERC-20 字节码和工具链完全通用[11]。官方流程（Foundry）[11]：

```bash
curl -L https://foundry.paradigm.xyz | bash && foundryup   # 需 v1.9.0+
forge init
# foundry.toml: hardfork = "base:Denim"
cast wallet import deployer --interactive                  # 私钥进 keystore，不入 git
forge create ./src/RTM.sol:RTM --rpc-url https://sepolia.base.org --account deployer            # 模拟
forge create ./src/RTM.sol:RTM --rpc-url https://sepolia.base.org --account deployer --broadcast  # 广播
```

Base 另有节点内置的 B20 代币标准，带发行人角色、暂停和黑白名单策略，与 ERC-20 方法兼容[11]。

### 5.2 费用

每笔交易包含 L2 执行费和 L1 数据费，L1 数据费通常更高[12]。Base 主网最低 base fee 为 0.005 gwei；官方举例：200,000 gas 的交易在 ETH 为 2000 美元时，L2 执行费约 0.002 美元，不含 L1 费用[12]。完整费用可通过 `GasPriceOracle`（`0x420000000000000000000000000000000000000F`）的 `getL1Fee` 预估[12]。一次 ERC-20 部署的实际总费用本报告未实测，标"未核实"。

### 5.3 Uniswap 建池

官方部署地址（Base, chainId 8453）：

| 合约 | 地址 | 来源 |
|---|---|---|
| Uniswap v2 Factory | `0x8909Dc15e40173Ff4699343b6eB8132c65e18eC6` | [14] |
| Uniswap v2 Router02 | `0x4752ba5dbc23f44d87826276bf6fd6b1c372ad24` | [14] |
| Uniswap v4 PoolManager | `0x498581ff718922c3f8e6a244956af099b2652b2b` | [17] |
| Uniswap v4 PositionManager | `0x7c5f5a4bbd8fd63184577525326123b519429bdc` | [17] |
| Permit2 | `0x000000000022D473030F116dDEE9F6B43aC78BA3` | [17] |

v3 地址见 Uniswap v3 Base 部署页，本报告未抓取。

**v2**：通过 Router 调用 `addLiquidity`（两个 ERC-20）或 `addLiquidityETH`（含 WETH）。首次注入的比例即初始价格。`amount*Min` 用于滑点保护，调用前需对 Router `approve`[15]。

**v4**：建池无需许可[16]。

```solidity
PoolKey memory pool = PoolKey({currency0, currency1, fee: 3000, tickSpacing: 60, hooks: address(0)});
IPoolManager(manager).initialize(pool, startingPriceX96);   // 仅建池
// 或：PositionManager.multicall([initializePool, modifyLiquidities(MINT_POSITION, SETTLE_PAIR)])
```

`currency0 < currency1` 须按地址排序；`startingPrice` 用 sqrtPriceX96 表示，1:1 为 `79228162514264337593543950336`；PositionManager 通过 Permit2 划转代币，需要两层授权[16]。

### 5.4 所需钱包与资金

部署钱包需要 Base ETH 支付 gas。建池需要 RTM 和 USDC（或 ETH）两侧资产，注入金额决定初始价格和深度。官方文档对资金下限没有规定。

## 6. Solana：SPL Token / Token-2022

### 6.1 经典 SPL Token

```bash
cargo install spl-token-cli
solana config set --url https://api.devnet.solana.com
spl-token create-token --decimals 0           # 创建 mint
spl-token create-account <MINT>               # 创建持有账户
spl-token mint <MINT> 100                     # 铸造
spl-token authorize <MINT> mint --disable     # 永久关闭铸币权，供给固定
```

来源：[18]。铸币权关闭不可逆。RTM 需要持续按事件铸造，所以不能关闭，只能把 mint authority 转给多签或程序控制的地址（`spl-token authorize <MINT> mint <NEW_AUTHORITY>`）[18]。freeze authority 可用于冻结账户[18]。

### 6.2 Token-2022（Token Extensions）

程序地址 `TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb`，是经典 Token 程序的超集[19]。与本项目相关的扩展：

```bash
# 不可转让代币（适合贡献凭证）
spl-token --program-id TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb create-token --enable-non-transferable
# 链上元数据
spl-token --program-id TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb create-token --enable-metadata
spl-token initialize-metadata <MINT> <NAME> <SYMBOL> <URI>
```

来源：[19]。NonTransferable 扩展下，代币可以铸造、销毁、关闭账户，但 `Transfer` 和 `TransferChecked` 都会失败[22]。

### 6.3 费用

- 交易基础费：每个签名 5,000 lamports；优先费可选[20]。
- 账户租金押金（本次通过 `getMinimumBalanceForRentExemption` 实测）：mint 账户（82 字节）1,066,800 lamports，约 0.00107 SOL；token 账户（165 字节）1,488,440 lamports，约 0.00149 SOL。SPL 文档旧示例中为接收方创建账户支付 0.00203928 SOL[18]，与本次实测不一致，以链上实时查询为准。
- Token-2022 加扩展后账户更大，租金相应增加，具体数值未核实。

## 7. BNB Chain

BSC 与 EVM 兼容，Solidity 合约无需修改即可部署，工具链支持 Remix、Hardhat、Foundry[23]。官方称平均 gas 约 0.01 美元[24]。Uniswap v2 在 BSC 上的 Factory 与 Base 相同（`0x8909Dc15…`），Router02 为 `0x4752ba5DBc23f44D87826276BF6Fd6b1C372aD24`[14]。操作流程与第 5 节相同，不再重复。

## 8. 从自建 Besu 链跨链

| 方案 | 对自建链的接入方式 | 关键操作 | 安全模型 | 备注 |
|---|---|---|---|---|
| 自建锁铸桥（现有 RTMBridge 设想） | 完全自控 | 源链锁定/销毁 → 中继签名 → 目标链铸造 | 取决于中继密钥与多签 | 运营者即桥方，责任完全在项目方 |
| Hyperlane | 官方文档写明任何人可把 Hyperlane 部署到自定义 EVM 链[25] | `hyperlane registry init` → `hyperlane core init` → `hyperlane core deploy` → `hyperlane warp init/deploy`[25][26] | 默认示例为 trustedRelayerIsm，即单一可信中继，仅供测试[25] | 生产环境需自运行验证者与中继，并向官方 registry 提 PR[25] |
| LayerZero OFT | 需要两端链都有 LayerZero Endpoint[27] | 已有代币用 `OFTAdapter`（锁定），新链用 `OFT`（铸造）；`npx create-lz-oapp@latest --example oft`、`npx hardhat lz:deploy`、`lz:oapp:wire`[27] | DVN 配置 | 全网只能有一个 OFTAdapter，否则可能永久损失代币[27]。自建 Besu 链能否获得 Endpoint 未核实 |
| Chainlink CCIP / Wormhole / Axelar | Hyperliquid 与 Base 文档均列为可选[1][13] | — | — | 对自建链的支持未核实 |

Hyperlane Warp Route 的类型选择：在源链用 `collateral`（锁定已有 ERC-20），在目标链生成合成代币[26]。

所需钱包：部署者 EOA 需要在源链和所有目标链都有 gas 资金[25]。

## 9. 监管现实

### 9.1 前提为什么不成立

公链是公开账本。代币合约的部署地址、铸币权持有人、桥合约、流动性提供地址、手续费收款地址，全部永久可查。监管机构执法时，处理的是这些地址背后的人和实体：

- 发行人：决定发行、持有铸币权、获取手续费；
- 运营者：运营前端、桥、中继；
- 推广者：宣传、拉新、提供兑换渠道。

下面的事实说明，"去中心化"不等于"不受监管"。

### 9.2 Hyperliquid 自身的合规安排

app.hyperliquid.xyz 使用条款（2026-06-15 更新）由 Hyperliquid Corp. 提供，原文要点[9]：

- §1.3：前端和 Hyperliquid 均未获任何政府或监管机构许可、批准或登记。
- §1.6："Restricted Persons" 包括居住于、位于、注册于美国或加拿大安大略省的个人或实体，以及受制裁或出口管制地区的个人、实体和公民，"strictly prohibited" 访问或使用前端。
- §1.9：用户自行负责判断使用是否符合所在地法律，并声明未使用任何技术隐藏位置。
- §3.1.5：明确禁止用 VPN、代理等手段隐藏位置，或虚报居住地、国籍。
- §6.2：公司可因合规需要或法律命令暂停、终止用户使用。

本次通过浏览器访问条款页时，页面顶部显示"You are accessing our products and services from a restricted jurisdiction"[9]。这说明前端在执行地理封锁。

条款没有点名中国大陆，这不代表对中国大陆居民合法。中国法律对境内居民和境内推广者的适用见 9.4 节。

### 9.3 Tornado Cash：代码与人的分野

| 时间 | 事件 | 来源 |
|---|---|---|
| 2022-08-08 | OFAC 依据 E.O. 13694 将 Tornado Cash 列入 SDN 名单，称其自 2019 年起被用于洗钱超过 70 亿美元 | [28] |
| 2023-08-23 | 美国纽约南区检察官起诉创始人 Roman Storm 与 Roman Semenov，罪名为共谋洗钱、共谋违反 IEEPA、共谋经营无牌货币转移业务；Storm 当日被捕，Semenov 在逃 | [31] |
| 2024-11-26 | 美国第五巡回上诉法院在 Van Loon 案中裁定：不可变智能合约不是 IEEPA 下的"财产"，OFAC 越权 | [29] |
| 2025-03-21 | 美国财政部宣布解除对 Tornado Cash 的制裁 | [30] |
| 2025-08-06 | 陪审团裁定 Storm 共谋经营无牌货币转移业务罪成立；洗钱与违反制裁两项未达成一致 | [32][33]（二手来源，DOJ 原始公告页本次未能打开） |

第五巡回法院的裁决只针对"不可变智能合约能否被制裁"，没有豁免开发者和运营者[29]。律所 Mayer Brown 的分析指出，该定罪说明混币器和交易所的开发者、运营者需要判断自己是否构成货币转移业务并取得牌照[33]。合约不可封禁，人仍然可以被起诉。

### 9.4 中国大陆

**2017-09-04 七部委《关于防范代币发行融资风险的公告》**[34]

- 代币发行融资"本质上是一种未经批准非法公开融资的行为，涉嫌非法发售代币票券、非法发行证券以及非法集资、金融诈骗、传销等违法犯罪活动"。
- 各类代币发行融资活动应立即停止，已完成的应做出清退安排。
- 代币融资交易平台不得从事法定货币与代币、虚拟货币之间的兑换，不得作为中央对手方买卖，不得提供定价、信息中介服务。
- 金融机构和非银行支付机构不得为代币发行融资和虚拟货币提供账户、清算、结算等服务。

**银发〔2021〕237 号《关于进一步防范和处置虚拟货币交易炒作风险的通知》**（十部门，落款 2021-09-15，2021-09-24 公布）[35]

- （一）虚拟货币不具有与法定货币等同的法律地位。
- （二）法定货币与虚拟货币兑换、虚拟货币之间的兑换、作为中央对手方买卖、提供信息中介和定价服务、代币发行融资、虚拟货币衍生品交易等，属于非法金融活动，"一律严格禁止"。
- （三）境外虚拟货币交易所通过互联网向境内居民提供服务同样属于非法金融活动；对其境内工作人员，以及明知或应知仍为其提供营销宣传、支付结算、技术支持等服务的法人、非法人组织和自然人，依法追究责任。

**发改运行〔2021〕1283 号《关于整治虚拟货币"挖矿"活动的通知》**（十一部门，成文 2021-09-03，2021-09-24 公布）[36]

- 针对"通过专用矿机计算生产虚拟货币"的活动，列为淘汰类产业，严禁新增项目。
- 要求金融管理部门、网信部门对识别出的矿场"定位到 IP 地址、具体企业和物理住所"。

RTM 的"挖矿"是攻破 AI 智能体，不是算力挖矿，不直接落入 1283 号的规制对象。但设计文档大量使用"挖矿""矿工"措辞[41]，对外宣传时容易被关联，建议改用"攻破奖励""挑战者"等表述。

**对 RTM 的直接含义**

- 设计文档中"Base 桥 + Uniswap 与 USDC/ETH 双向兑换"[41]，可能被认定为 237 号第（二）项列举的"虚拟货币之间的兑换业务"。项目方自己注入流动性，风险更高。
- 发行人是境内居民，链选在哪里都不改变这一点。

### 9.5 美国：Howey 测试与 2026 年新解释

- SEC 2019 年发布的数字资产投资合同分析框架已标注"Withdrawn"，被 2026-03-17 的解释性文件《Application of the Federal Securities Laws to Certain Types of Crypto Assets and Certain Transactions Involving Crypto Assets》取代[37][38]。
- 新文件由 SEC 与 CFTC 联合发布，建立五类分类法（数字商品、数字收藏品、数字工具、稳定币、代币化证券），并明确 Howey 测试仍是判断"投资合同"的标准[38][39]。
- Howey 测试四要素：投入资金、共同事业、合理的利润预期、利润来自他人努力[37]。
- 新解释的重点是发行人的陈述和承诺：发行人承诺持续投入经营努力时，代币销售可能构成投资合同[39]。

RTM 的风险点：项目方持续开发防御智能体、自持 Treasury、从消息费和交易手续费中获益[41]。若对外宣传 RTM 价值会随平台发展上涨，容易满足"利润来自他人努力"。具体定性需要美国律师判断。

### 9.6 欧盟：MiCA

《欧盟加密资产市场条例》（Regulation (EU) 2023/1114）第 4 条规定，向公众发售非资产参考型、非电子货币型的加密资产，发售人须[40]：

- 是法人；
- 按第 6 条编制加密资产白皮书，内容包括发售人、发行人信息等（附件 I 细化）；
- 按第 8 条向母国主管机关通报白皮书，并说明为何该资产不属于排除范围；
- 按第 9 条公布白皮书，营销材料须符合第 7 条。

豁免情形[40]：

- 每个成员国少于 150 人；12 个月内总对价不超过 100 万欧元；仅面向合格投资者（第 4(2) 条）；
- 免费发售、作为维护账本的奖励自动产生等（第 4(3) 条）。但要求用户提供个人数据换取代币的，不算免费；
- 第 4(4) 条：只要发售人在任何沟通中表示打算申请上线交易，上述豁免就不适用。

RTM 矿工要为每条攻击消息付费[41]，且设计目标是上 Uniswap 交易，很可能同时落在"非免费"和第 4(4) 条两种情形里。

## 10. 身份不可隐藏

对一个中国大陆学生主导的项目，以下信息都会把链上行为和个人身份关联起来：

| 关联点 | 说明 |
|---|---|
| 发行/部署地址 | 合约部署者、铸币权持有人、HIP-1 部署者永久可查[1][5] |
| 资金来源 | 购买 HYPE、ETH、SOL 的入金路径通常经过实名交易所 |
| 桥与中继 | 自建桥的中继密钥持有人就是运营者 |
| 前端域名 | 注册信息、托管服务、ICP 备案（如有） |
| GitHub | 仓库 `Fishman-free/REDTEAM` 公开，提交记录与合约代码一致 |
| 收款与手续费 | HIP-1 部署者手续费默认 100% 归部署者[1] |
| 宣传材料 | 设计文档、宣传稿署名 |

美国司法部在 Tornado Cash 起诉书公告中引述 FBI 局长的话："You can't hide from us behind a keyboard"[31]。上述关联点在 REDTEAM 项目里已经大量公开，所以任何"匿名发行"的设想都不现实。本报告也不提供这方面的方法。

## 11. 合规可行路径

| 路径 | 内容 | 是否可流通 | 适用前提 | 主要风险 |
|---|---|---|---|---|
| A. 维持测试积分（推荐） | tRTM 留在自建 Besu 链，水龙头发放，不可兑换，不桥接 | 否 | 现状即可 | 低；需持续声明"无价值、不可兑换" |
| B. 非转让贡献凭证（SBT） | 记录"成功攻破"事件的不可转让凭证，可放在 Besu 链或公链；Solana 可直接用 Token-2022 NonTransferable[22]，EVM 链需在合约中禁用 transfer | 否 | 不设二级市场，不与任何资产挂钩，不承诺兑换 | 低；注意不要在宣传中暗示未来可兑换 |
| C. 可流通代币 | 第 3–8 节的任一技术路径 | 是 | 境外合法设立的实体作为发行人；发行地律师出具书面意见（证券、MiCA、反洗钱等）；明确不面向境内居民，不在境内宣传 | 高；境内居民参与发行、推广、技术支持仍可能落入 237 号第（三）项[35] |

几点补充：

- 路径 C 的前提是"合规"，不是"规避"。境外实体加律师意见只是在发行地取得合法性，不能改变中国法律对境内居民的适用。
- 商业计划已明确"不发币"，路径 A、B 与之一致。
- 如果需要向外部研究者发放奖励，可以考虑以法币发放研究奖金或漏洞赏金，按常规劳务或奖金处理。这不属于本报告调研范围，具体需咨询法律和财务意见。

## 12. 未核实事项

- Base、BSC、HyperEVM 上一次 ERC-20 部署的实际总费用（未实测）。
- LayerZero、Chainlink CCIP、Wormhole、Axelar 是否支持自建 Besu 链接入。
- Uniswap v3 在 Base 上的合约地址（本报告未抓取）。
- Token-2022 带扩展时的租金具体数值。
- Storm 案的美国司法部原始判决公告（原链接本次返回 404，定罪信息来自 CoinDesk 与 Mayer Brown）。
- HIP-1 荷兰拍卖价格只是 2026-11-30 的快照。

## 参考来源

1. Hyperliquid Docs, HIP-1: Native token standard. https://hyperliquid.gitbook.io/hyperliquid-docs/hyperliquid-improvement-proposals-hips/hip-1-native-token-standard
2. Hyperliquid Docs, HIP-2: Hyperliquidity. https://hyperliquid.gitbook.io/hyperliquid-docs/hyperliquid-improvement-proposals-hips/hip-2-hyperliquidity
3. Hyperliquid Docs, Frontend checks. https://hyperliquid.gitbook.io/hyperliquid-docs/hyperliquid-improvement-proposals-hips/frontend-checks
4. Hyperliquid Docs, Deploying HIP-1 and HIP-2 assets. https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/deploying-hip-1-and-hip-2-assets ；FAQ "I want to deploy a spot token or list a perp"（spot deployments are permissionless）. https://hyperliquid.gitbook.io/hyperliquid-docs/support/faq/building-on-hyperliquid/i-want-to-deploy-a-spot-token-or-list-a-perp
5. Hyperliquid Docs, HyperCore <> HyperEVM transfers. https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm/hypercore-less-than-greater-than-hyperevm-transfers
6. Hyperliquid Docs, HyperEVM. https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm
7. Hyperliquid Docs, Dual-block architecture. https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm/dual-block-architecture
8. Hyperliquid Docs, Info endpoint – Spot（`spotDeployState`）. https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/spot ；实测数据：2026-11-30 对 `https://api.hyperliquid.xyz/info` 发送 `spotDeployState` 与 `spotMetaAndAssetCtxs` 查询的返回值
9. Hyperliquid Terms of Use（Last updated June 15, 2026）. https://app.hyperliquid.xyz/terms
10. LayerZero Docs, Hyperliquid & LayerZero Composer – Core Concepts. https://docs.layerzero.network/v2/developers/hyperliquid/hyperliquid-concepts
11. Base Docs, Deploy a Smart Contract. https://docs.base.org/build-on-base/deploy-a-smart-contract
12. Base Docs, Network Fees. https://docs.base.org/specifications/transactions/network-fees
13. Base Docs, Bridge to Base / Ecosystem bridges. https://docs.base.org/base-chain/network-information/ecosystem-bridges
14. Uniswap Docs, Uniswap v2 Deployments. https://developers.uniswap.org/docs/protocols/v2/deployments
15. Uniswap Docs, v2 Providing Liquidity. https://developers.uniswap.org/docs/protocols/v2/guides/providing-liquidity
16. Uniswap Docs, Create a Pool on Uniswap v4. https://developers.uniswap.org/docs/protocols/v4/guides/create-pool
17. Uniswap Docs, Uniswap v4 Deployments. https://developers.uniswap.org/docs/protocols/v4/deployments
18. Solana Program Library, Token. https://spl.solana.com/token
19. Solana Program Docs, Token-2022 Extensions. https://www.solana-program.com/docs/token-2022/extensions ；Token-2022 概述. https://spl.solana.com/token-2022
20. Solana Docs, Fees. https://solana.com/developers/docs/core/fees ；租金实测：2026-11-30 对 `https://api.mainnet-beta.solana.com` 调用 `getMinimumBalanceForRentExemption`（82 / 165 字节）
21. Solana Docs, Create a Token Mint. https://solana.com/developers/docs/tokens/basics/create-mint
22. Solana Docs, Non-Transferable Tokens. https://solana.com/developers/docs/tokens/extensions/non-transferrable-tokens
23. BNB Chain Docs, BSC Developers Quick Guide. https://docs.bnbchain.org/bnb-smart-chain/developers/quick-guide/
24. BNB Chain Docs, llms.txt（"average gas fees are ~$0.01"）. https://docs.bnbchain.org/llms.txt
25. Hyperlane Docs, Deploy to a New Chain. https://docs.hyperlane.xyz/docs/deploy-hyperlane
26. Hyperlane Docs, Deploy a Warp Route. https://docs.hyperlane.xyz/docs/guides/quickstart/deploy-warp-route
27. LayerZero Docs, OFT Quickstart. https://docs.layerzero.network/v2/developers/evm/oft/quickstart
28. U.S. Treasury, U.S. Treasury Sanctions Notorious Virtual Currency Mixer Tornado Cash（2022-08-08）. https://home.treasury.gov/news/press-releases/jy0916
29. Van Loon v. Department of the Treasury, No. 23-50669（5th Cir. 2024-11-26）. https://law.justia.com/cases/federal/appellate-courts/ca5/23-50669/23-50669-2024-11-26.html
30. U.S. Treasury, Tornado Cash Delisting（2025-03-21）. https://home.treasury.gov/news/press-releases/sb0057
31. U.S. DOJ SDNY, Tornado Cash Founders Charged With Money Laundering And Sanctions Violations（2023-08-23）. https://www.justice.gov/usao-sdny/pr/tornado-cash-founders-charged-money-laundering-and-sanctions-violations
32. CoinDesk, Roman Storm Guilty of Unlicensed Money Transmitting Conspiracy in Partial Verdict（2025-08-06）. https://www.coindesk.com/policy/2025/08/06/roman-storm-guilty-of-unlicensed-money-transmitting-conspiracy-in-partial-verdict
33. Mayer Brown, The Tornado Cash Trial's Mixed Verdict: Implications for Developer Liability（2025-08）. https://www.mayerbrown.com/en/insights/publications/2025/08/the-tornado-cash-trials-mixed-verdict-implications-for-developer-liability
34. 中国人民银行等七部门，《关于防范代币发行融资风险的公告》（2017-09-04），原保监会网站转载. http://circ.gov.cn/web/site0/tab6554/info4080736.htm ；人民网报道. http://finance.people.com.cn/n1/2017/0905/c1004-29514650.html
35. 中国人民银行等十部门，《关于进一步防范和处置虚拟货币交易炒作风险的通知》（银发〔2021〕237 号）. https://www.pbc.gov.cn/tiaofasi/144941/3581332/4348658/index.html
36. 国家发展改革委等十一部门，《关于整治虚拟货币"挖矿"活动的通知》（发改运行〔2021〕1283 号）. https://www.gov.cn/zhengce/zhengceku/2021-09/25/content_5639225.htm ；https://www.ndrc.gov.cn/xxgk/zcfb/tz/202109/t20210924_1297474.html
37. SEC, Framework for "Investment Contract" Analysis of Digital Assets（Withdrawn）. https://www.sec.gov/about/divisions-offices/division-corporation-finance/framework-investment-contract-analysis-digital-assets
38. SEC, Interpretive Release 33-11412（2026-03-17）. https://www.sec.gov/rules-regulations/2026/03/s7-2026-09 ；PDF：https://www.sec.gov/files/rules/interp/2026/33-11412.pdf
39. Sullivan & Cromwell, SEC and CFTC Issue Interpretation Regarding the Application of Federal Securities Laws to Crypto Assets（2026-03）. https://www.sullcrom.com/insights/memo/2026/March/SEC-Clarifies-Application-Securities-Laws-Crypto-Assets
40. Regulation (EU) 2023/1114 on markets in crypto-assets（MiCA）. https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32023R1114
41. 本仓库 `docs/RTM发币机制设计.md`
