# Resident Evil 4 VR (Meta Quest) 简体中文汉化补丁

面向 Meta Quest 平台正版《生化危机4 VR》（`com.Armature.VR4`，版本 `v2.3` / `versionCode 203`）的非官方简体中文汉化补丁与本地化构建工具。

补丁以独立增量包 `pakchunk0-Android_ETC2_P.pak`（约 271 KB）的形式覆盖游戏英文语言包 `VR4/Content/Localization/VR4/en/VR4.locres`。由于原版游戏主力字体资产已默认挂载内置回退字库 `DroidSansFallback`，无需修改字体文件、无需重打包主程序 APK，也不影响已有游戏存档。

## 适用版本与覆盖范围

- **目标应用**：`com.Armature.VR4`（Meta Quest 商店正版）
- **目标版本**：`v2.3`（`versionCode = 203`，对应 `patch.203.com.Armature.VR4.obb`）
- **语言加载规则**：补丁替换 `en` 语言包；Quest 系统为中文或英文时均默认加载中文界面与字幕（无需更改系统语言）
- **覆盖内容**：共 23 个命名空间、4,131 条键（去重后 3,357 条文本），包含主线过场字幕、无线电对话、全部文件与信件、武器/道具/宝藏说明、商人菜单、VR 舒适度与控制设置、新手教程、游戏手册、靶场以及雇佣兵模式。
- **译文对照**：仓库 `translations/VR4_zh-CN.tsv` 完整收录英文原文、日文官方译本与简体中文三语对照，便于二次校对与微调。

## 仓库结构

```text
.
├── release/
│   ├── pakchunk0-Android_ETC2_P.pak  # 预构建的 UE4 PAK v9 增量补丁（约 271 KB）
│   ├── VR4.locres                    # 预构建的 UE4 v2 本地化二进制文件
│   └── SHA256SUMS.txt                # 发布文件 SHA-256 校验值
├── translations/
│   ├── VR4_zh-CN.tsv                 # 英 / 日 / 简中三语对照表（UTF-8 BOM，可直接用 Excel 编辑）
│   └── VR4_zh-CN.json                # 结构化简体中文映射表（供打包脚本直接读取）
├── data/
│   └── locres_schema.json            # VR4.locres 键顺序与哈希索引结构（不含原版文本资源）
├── scripts/
│   ├── build_patch.py                # 从 TSV / JSON 重新编译 VR4.locres 与增量 .pak
│   └── deploy_quest_adb.py           # 通过 ADB 原位追加安装及一键无损回滚脚本
└── LICENSE
```

## 安装方法

### 方法一：使用 ADB 脚本原位安装（推荐）

原版 `patch.203.com.Armature.VR4.obb` 为无压缩（Store）ZIP 容器，体积约 4.23 GB，距 ZIP32 4 GiB 上限仍有约 58 MiB 余量。`scripts/deploy_quest_adb.py` 会先将原版 OBB 末尾约 280 字节的 ZIP 中央目录备份至本地 `backup/` 目录，再将 271 KB 补丁原位追加至头显 OBB 末尾，无需来回传输 4 GB 文件，且支持逐字节无损还原。

前提：电脑已安装 Python 3.10+ 与 Android Platform Tools（`adb`），Quest 已开启开发者模式并通过 USB 或无线调试连接。

```bash
# 查看已连接的 Quest 设备
adb devices

# 无线调试连接示例（按头显实际地址替换）
adb connect <QUEST_IP>:<PORT>

# 安装补丁（自动先备份原版 OBB 尾部目录，并校验 SHA-1）
python scripts/deploy_quest_adb.py --install

# 若有多台设备或 adb 不在 PATH 中，可显式指定参数
python scripts/deploy_quest_adb.py --install --device <SERIAL_OR_IP:PORT> --adb /path/to/adb
```

卸载并还原官方原版 OBB（需要保留本地 `backup/` 目录）：

```bash
python scripts/deploy_quest_adb.py --rollback
```

### 方法二：手动使用 7-Zip 写入 OBB

如果不使用脚本，也可手动将补丁加入 OBB：

1. 将 Quest 头显内 `/sdcard/Android/obb/com.Armature.VR4/patch.203.com.Armature.VR4.obb` 备份并复制到电脑。
2. 用 7-Zip 打开该 `.obb` 文件，进入内部的 `VR4/Content/Paks/` 目录。
3. 将 `release/pakchunk0-Android_ETC2_P.pak` 拖入该目录（确认压缩方式为 **仅存储 / Store**，不得启用压缩，且总大小不得超过 4 GiB）。
4. 将修改后的 `patch.203.com.Armature.VR4.obb` 覆写回 Quest 头显对应目录。

## 自行修改译文与重新构建

如需调整游戏内任意文本或参与润色：

1. 使用电子表格软件或文本编辑器修改 `translations/VR4_zh-CN.tsv` 中的 `Chinese` 列。
   - 请保留原文中的引擎富文本标签（如 `<Bold24>`、`</>`、`<img id="MercStar"/>`）、占位符（如 `{0}`、`{color=10}`、`{Handedness:右|左}`）、分页符 `@` 以及道具条目的 `//` 前缀。
   - 单元格内换行分别以字面量 `\r\n` / `\n` 表示，打包时会自动还原，无需手动调整换行符类型。
2. 重新验证并编译补丁：

```bash
python scripts/build_patch.py --from-tsv --selftest
```

3. 推送更新后的补丁到头显：

```bash
python scripts/deploy_quest_adb.py --install
```

## 已知局限

- 游戏内极少数直接绘制在纹理贴图上的美术字（如部分章节结算面板标题、主标题 Logo、场景路牌/海报）以及 `main.203` 中的 47 段 `.bk2` 动作教学录像未作修改，不影响正常游玩与剧情理解。
- 若极个别 3D 装饰标题使用了不含东亚字形的离线距离场字体（`SchmutzPro-DISTANCEFIELD`）导致缺字，可在 `VR4_zh-CN.tsv` 中将对应条目改回英文后重新打包。
- 本补丁仅适配 `versionCode = 203`（v2.3）；如官方后续推送新版本，需重新核对 OBB 文件名及 `.locres` 键表结构。

## 许可与免责声明

- 本仓库中的构建/部署脚本及简体中文译文遵循 [MIT License](LICENSE)。
- 《生化危机4 VR》（Resident Evil 4 VR）的游戏程序、美术、音频及原版剧本版权归 Capcom Co., Ltd.、Armature Studio 及 Meta Platforms, Inc. 所有。本仓库不包含任何原版游戏 APK、原版数据包或其他受版权保护的游戏二进制资产，仅供已购买正版游戏的玩家用于学习与本地化交流。
