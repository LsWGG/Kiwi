---
name: kiwi-pet
description: 为 Kiwi 设计、检查、打包或修复桌面宠物包（pet.json + SVG 矢量图 + 动作编排），可产出不同风格、不同动作编排的宠物 zip 并导入 Kiwi。用户提到“桌宠”“桌面宠物”“宠物包”“宠物形象/动作”时使用。
---

# Kiwi 桌面宠物开发

桌面宠物包是 **`pet.json` + `assets/*.svg`** 的 zip，由 Kiwi 内置动作引擎驱动，
不包含任何可执行脚本。完整字段以仓库 `docs/PET_SPEC.md` 为准；示例在
`docs/examples/pets/kiwi-demo/`。设计思路与主题插件一致：先确定风格与视觉语言，
再做资产，最后按规范编排动作并校验导入。

## 交付物

```
my-pet/
  pet.json          # 必须：manifest + 动作编排
  README.md         # 可选：设计说明与动作列表
  assets/           # 每个动作引用的 SVG
    idle.svg
    ...
```

打包后必须为 `.zip`（根目录或唯一子目录包含 `pet.json`）：

```bash
cd my-pet && zip -r ../my-pet.zip .
```

## 设计流程

1. **明确角色与风格**：先确定宠物的性格、主色、轮廓与表情语言（例如「安静陪伴型」或
   「活泼互动型」）。宠物会出现在任意主题（亮 / 暗 / 自定义主题）与背景之上，建议：
   - 透明背景、清晰的深色描边或高对比轮廓，避免在复杂壁纸上糊成一团；
   - 正方形 `viewBox`（如 `0 0 200 200`），主体占画面 70–85%，留出动画摆动空间；
   - 尺寸 120–320px 下仍可辨认，细节优先用大色块与简洁线条。
2. **决定动作编排**（不要固化在单一形象里）：
   - 至少设计 `idle` 待机动作，可叠加 `float` / `pulse` 等循环动画；
   - 为 `click` 设计 2–5 条性格化文案，可配 `bounce` / `hop` / `spin` 等动画；
   - 为 `drag`、`arrive`、`study`、`idle_long` 设计情境反应（例如被拎起来、学习陪伴、打盹）；
   - 为 `auto` 设计 2–5 个随机小动作（伸懒腰、转圈、东张西望、漫步等），用 `weight` 控制比例
     （1–10），多个 `auto` 动作能让宠物更“有生命力”；
   - 每个动作可独立上传 SVG（`"svg": "assets/xxx.svg"`），留空则复用内置小猕猴桃形象，
     仅靠动画与文案也能形成差异。
3. **绘制 SVG 资产**：
   - UTF-8 `.svg`，透明背景，单张 ≤ 512 KB；
   - 不要写 `<script>`、`on*` 事件、`foreignObject`、外链文字/图片、`@import`，导入时会
     自动清洗（移除）且可能拒绝；
   - 优先使用 path / circle / ellipse / linearGradient / radialGradient 等矢量元素，
     避免内嵌大位图。
4. **填写 `pet.json`**：
   - `key` 使用唯一小写 slug（`^[a-z0-9][a-z0-9-]{1,63}$`，不要使用保留的 `kiwi`）；
   - `kind` 必须为 `"pet"`，`name` 1–40 字，`actions` 1–24 个；
   - `trigger` 只能是 `idle / click / drag / auto / idle_long / study / arrive`；
   - `animation` 只能是 `none / float / bounce / sway / hop / spin / pulse / shake / sleep / wander / stretch`；
   - 每个动作 `id` 在宠物内唯一（1–40 位字母 / 数字 / `_` / `-`）；
   - `lines` 最多 12 条、每条 ≤200 字；`duration_ms` 600–8000；`weight` 1–10。
5. **校验与导入**：
   - 开发时可先启动 Kiwi，在「设置 → 桌面宠物」点击「导入宠物」上传 zip；
   - 或调用 `POST /api/pet/import`（multipart 字段 `file`，重名时 `?overwrite=true`）；
   - 导入成功后点击「应用」查看实际效果，检查待机、点击、拖动与随机动作；
   - 也可用 `curl -F "file=@my-pet.zip" http://127.0.0.1:8011/api/pet/import` 做接口校验。

## 参考与套件

- 完整规范：`docs/PET_SPEC.md`
- 示例宠物：`docs/examples/pets/kiwi-demo/`（`pet.json` + `assets/idle.svg` + `assets/greet.svg`）
- 接口下载：`GET /api/pet/dev-kit`（zip，含规范、skill 与示例）、`GET /api/pet/spec`
- 用户可在设置页导出任意宠物作为二次创作起点（`GET /api/pet/pets/{pet_id}/export`）。

## 设计建议

- 让每个动作的差异可感知：`idle` 安静、`click` 有明显情绪反馈、`idle_long` 收敛为打盹、
  `study` 给学习上下文一点陪伴感（打气 / 提醒休息）。
- 保持动画与图形匹配：圆润角色适合 `pulse` / `bounce`，细长角色适合 `sway` / `spin`，
  不要让 `spin` 暴露不对称或带文字的图形。
- 亮 / 暗主题都会使用同一套 SVG，避免只用深色或只用浅色的线条；必要时加一层浅色 / 深色描边。
- 导出后再导入一次，确认 `pet.json`、`assets/` 与全部动作完整往返。
