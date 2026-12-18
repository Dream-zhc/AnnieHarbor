# ARKit 52 模型与咬字

用户要求找能体现咬字的 3D 模型。安娜、弱音这类 MMD 模型嘴部只有 8 个左右的形态，A2F 输出的 52 个 ARKit 通道得压成几个元音，圆唇程度、露齿、嘴角拉伸都会丢。所以只找带完整 ARKit 52 形态（Perfect Sync）的模型，让 52 个通道逐个直接驱动。

[一览](ARKit模型一览.png) · [咬字对比](ARKit模型咬字对比.png) · [Avaturn 演示（带声音）](Avaturn-ARKit口型演示.mp4) · [VRoid 演示（带声音）](VRoid完美同步口型演示.mp4)

## 找到的模型

四个模型已放进本机 `sidecars/ARKit模型/`（已加进 `.gitignore`，来源与许可写在目录里的 `来源与许可.txt`），工作台下拉框可直接选：

| 下拉框名称 | 来源 | 风格 | 许可 | 大小 |
| --- | --- | --- | --- | --- |
| Avaturn 写实（非商用） | TalkingHead 示例 `avaturn.glb`，Avaturn 制作 | 写实女性，长发 | 仅限非商业用途 | 13.8 MB |
| VRoid · 完美同步（可商用） | hinzka/52blendshapes-for-VRoid-face 女性素体 | 动漫女性，短发 | 个人与商用均可，可再配布、改变，无需署名 | 23.3 MB |
| RPM 棕发（非商用） | TalkingHead 示例 `brunette.glb`，Ready Player Me 制作 | 卡通写实，戴眼镜 | CC BY-NC 4.0 | 4.7 MB |
| 写实 · MPFB（CC0） | TalkingHead 示例 `mpfb.glb`，Blender + MPFB（MakeHuman） | 写实，长相普通 | CC0 | 36.8 MB |

都带完整 52 个 ARKit 形态，头、眼、牙、舌（有的还有眉、睫毛）各自的网格都有。

另外两类看过但没接：

- **FaceNinja sample-heads**（Hugging Face，CC BY 4.0，署名 FaceNinja）：MetaHuman 拓扑的写实头像，带 52 个 ARKit 形态和 4K 贴图，最写实。但全是光头，每个 GLB 约 100 MB，超过网页 64 MB 上限，要先压贴图才能用。
- **Ready Player Me**：2026-01-31 已停止服务，不能再生成新形象；已有的示例文件还能用（即上面的 RPM 棕发）。

## 改了什么

- **ARKit 模型直接用 52 个通道**：GLB/VRM 里能认出 40 个以上 ARKit 形态（忽略大小写、下划线和前缀）就走这条路，形态名对应哪个通道就写哪个通道；头、眼、牙、舌、眉、睫毛各网格一起动，不再压成元音。大肥鱼这类非 ARKit 的 GLB 照旧。
- **写实材质**：ARKit 模型加中性环境光（RoomEnvironment）；皮肤、牙齿、舌头、眼睛的金属度强制为 0。不少导出把金属度留成默认 1，没有环境光时牙齿会发灰发黑。
- **取景**：特写按会被表情形态推动的顶点（即脸）定位，不再依赖各家命名不同的头部骨骼。
- **兼容**：Meshopt 压缩；VRM 0.x 转 180° 面向相机；头颈骨骼认 `neck/head`、`Neck/Head`（可带 mixamorig 前缀）、`J_Bip_C_Neck/Head`；没有骨骼动画的模型每帧先回到原姿态再叠加头动，不会越转越多。
- **本机只读服务**：后端放行上述四个文件，`.vrm` 按 glTF 二进制返回。

实现在 [face-glb.ts](../../../web/src/face-glb.ts)、[face-glb-rig.ts](../../../web/src/face-glb-rig.ts)（`arkitMorphIndex`、`isArkitRig`）、[local-avatar.ts](../../../web/src/local-avatar.ts)、[local_avatar.py](../../../packages/annie-web/src/annie_web/local_avatar.py)。

## 实测

用隔离运行时只绑 `annie-b`/`roomv3`，开测前确认 roomv3 上没有真机在线，现场不会出声。四个模型都能加载，同一句「请一字不差地念：八百标兵奔北坡，炮兵并排北边跑。先生你好，我叫小安妮。」：

- **Avaturn**：闭唇、露齿的 i/e、圆唇的 o/u、张大的 a 四种口型一眼能分开；还能看到唇形前突、嘴角拉伸这些过渡。
- **VRoid 完美同步**：口型同样分得开，动漫画法（粉色口腔、白色齿边）。
- **弱音（MMD，校准后）**：闭唇和张嘴分得开，露齿和圆唇看不太出区别。

`npm --prefix web test` 230 项、`tests/test_local_avatar.py` 5 项通过，前端已重新构建。测试用的运行时、临时根目录、下载中转已清理。

## 局限

- 写实里最好看的 Avaturn、RPM 都只能非商用；能商用的是 VRoid 完美同步（动漫）和 MPFB（写实但普通）。要商用的写实形象，可以在 Avaturn 自己生成（据 TalkingHead 的说明，商用需要告知 Avaturn 并遵守附加条款），或在 FaceNinja 素材上补头发、压贴图。
- Avaturn 张大嘴时口腔里偏灰，嘴部贴图和预览光照还可以再调。
- 舵机监控页的 21 个表面锚点已对 ARKit 52 模型（Avaturn、VRoid 完美同步等）完成按形态位移质心自适应，并修正 VRM 0.x 头颈俯仰/歪头方向；Avaturn 与 VRoid 均已实拍验过 21 锚点精准贴合。
- 真机舵机上能不能还原这种咬字细节，取决于嘴部舵机的数量和布置。
