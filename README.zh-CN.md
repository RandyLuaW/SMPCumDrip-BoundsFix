# SMP Cum Drip 拉丝包围体修复

一个可完全回滚的小工具，用来解决 **HDT-SMP 网格在仍然可见时被引擎整块剔除**的问题。
为 *SMP Cum Drip* 的拉丝而写，但原因是通用的：任何 Skyrim SE 蒙皮网格都适用。

```
python scripts/boundsfix.py audit   --root "<mod>\meshes\SMPCumDrip" --recurse
python scripts/boundsfix.py apply   --root "<mod>\meshes\SMPCumDrip" --recurse --apply
python scripts/boundsfix.py restore --root "<mod>\meshes\SMPCumDrip" --recurse --apply
```

只依赖 Python 3.8+。不安装任何东西、不替换插件、不改 ESP / XML / 脚本。

## 症状

贴近拉丝、或退后一点转动相机让拉丝靠近画面边缘，整块网格会瞬间消失；
**物理完全静止时也会发生** —— 所以它看起来像渲染问题，而不是物理问题。

## 原因

引擎用 NIF 里**存储的包围球**做剔除，而那颗球是导出时按**绑定位形**算的、而且算得很紧
（本 mod 半径只有 0.7~30，`存储半径 / 最远顶点距离 = 1.00000`）。
SMP 拉丝运行时永远不在绑定位形上：它下垂、摆动、被拉伸 —— 几何跑掉了，球还留在原地。

于是：

* **相机贴近** → 视锥收窄 → 那颗又小又旧的球先出视锥；
* **转动相机**让拉丝移到画面边缘 → 球先越过某个侧平面。

两种情况下网格其实还在视锥里，但引擎认为不是。

其它可能的剔除依据已逐一排除：这些 NIF **没有 `BSBound`、没有 `NiLODNode`/`NiSwitchNode`/`BSMultiBound*`**，
根节点不是 `BSFadeNode`，根与 shape 的平移都是 0 —— 引擎手里只有那颗球。

## 修法

对每个带蒙皮的 `BSTriShape`：

| 字段 | 改前 | 改后 |
|---|---|---|
| `BSTriShape.Bounding Sphere` 圆心 | 绑定位形中心 | 该 shape 自身几何中心 |
| `BSTriShape.Bounding Sphere` 半径 | 紧贴（0.7~30） | **512** |
| `NiSkinData` 每根骨的 `Bounding Sphere Radius` | 紧贴 | **512** |

为什么不改成"算得准"的值：运行时几何一直在动，离线算不准 —— 实测在 `TRX Futanari addon` 上
"按顶点重算 / ×2 / 逐骨 ×4"全都无效，只有 512 有效。放大的球只会影响剔除判定，不影响外观。

在 *SMP Cum Drip* 上：**69 个 NIF、69 个 shape、每份 6~64 根骨**，每份 `16 + 4×骨数` 字节，
**合计 4,721 字节**；文件尺寸、块数、所有 offset 全部不变。

## 安全

* `apply` 默认 **dry-run**，必须加 `--apply` 才写；写前建 `<文件>.orig.bak`，
  且**备份与当前文件不一致时拒绝写入**（说明那份备份是别的版本，不能当回滚锚点）。
* 每次写入都会重新解析自证：新半径、每根骨半径、文件长度、以及"改动字节必须落在预期字段内"
  （`outside=0`）。
* `apply` **幂等**：已经是目标半径的文件自动跳过，mod 更新后可直接重跑。
* `restore` 把备份写回并校验 md5。

需要**完全重启游戏**（NIF 在启动时读取）。

## 许可

脚本：MIT，见 [LICENSE](LICENSE)。
*SMP Cum Drip* 本体**不包含**在本仓库中，版权与许可归原作者（GPL-3.0 + CommonLibSSE-NG 的
Modding/Linking 例外），见 [NOTICE.md](NOTICE.md)。
