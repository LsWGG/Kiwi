# Kiwi 桌面宠物包规范（Pet Package 1.0）

桌面宠物包是一个 `.zip` 文件，用声明式 `pet.json` 描述一只宠物的外观、动作编排与对话文案。
导入 Kiwi 后可在「设置 → 桌面宠物」中管理与切换；宠物包不执行任意 JavaScript，只使用
SVG 矢量图与 Kiwi 内置动作引擎。

## 目录结构

```
my-pet/
  pet.json          # 必须：清单与动作编排
  README.md         # 可选：作者、来源与使用说明
  assets/           # 必须（当动作引用 SVG 时）：矢量图
    idle.svg
    greet.svg
    ...
```

`pet.json` 可以在 zip 根目录，也可以位于唯一的顶层目录内（如 `my-pet/pet.json`）。
所有 `svg` 引用必须是 `assets/` 下的相对路径，不允许 `..` 或绝对路径。

## pet.json

```json
{
  "manifest_version": 1,
  "kind": "pet",
  "key": "neon-cat",
  "name": "霓虹猫猫",
  "version": "1.0.0",
  "description": "一只会陪你学习的霓虹小猫。",
  "author": "Kiwi",
  "size": 120,
  "smart": true,
  "actions": [
    {
      "id": "idle",
      "name": "安静待机",
      "trigger": "idle",
      "animation": "float",
      "lines": [],
      "weight": 1,
      "enabled": true,
      "duration_ms": 1600,
      "svg": "assets/idle.svg"
    }
  ]
}
```

### 顶层字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `manifest_version` | 否 | 固定 `1` |
| `kind` | 是 | 固定 `"pet"` |
| `key` | 是 | 全局唯一标识：`^[a-z0-9][a-z0-9-]{1,63}$`，发布后不建议修改；保留 `kiwi` 给内置宠物 |
| `name` | 是 | 显示名称，1–40 字符 |
| `version` | 否 | 版本号，默认 `1.0.0`，最长 32 字符 |
| `description` | 否 | 简介，最长 600 字符 |
| `author` | 否 | 作者，最长 80 字符 |
| `size` | 否 | 默认显示尺寸（64–320 px），默认 120 |
| `smart` | 否 | 是否开启智能互动（自动动作、学习陪伴、久坐打盹等），默认 `true` |
| `actions` | 是 | 动作列表，1–24 个 |

### 动作字段 `actions[]`

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | 是 | 动作标识：1–40 位字母 / 数字 / `_` / `-`，同一宠物内唯一 |
| `name` | 是 | 动作名称，1–40 字符 |
| `trigger` | 否 | 触发时机，见下表，默认 `auto` |
| `animation` | 否 | 动画效果，见下表，默认 `bounce` |
| `lines` | 否 | 互动气泡文案（最多 12 条、每条 ≤200 字）；留空不显示气泡 |
| `weight` | 否 | 同一触发时机的随机权重（1–10），默认 1 |
| `enabled` | 否 | 是否启用，默认 `true` |
| `duration_ms` | 否 | 动作与气泡展示时长（600–8000 ms），默认 1600 |
| `svg` | 否 | `assets/` 下 SVG 相对路径；留空则使用内置小猕猴桃形象 |

### 触发时机 `trigger`

| 值 | 含义 |
|---|---|
| `idle` | 待机：没有其他动作时持续展示（建议只配置一个） |
| `click` | 被点击时触发；未配置时使用内置问候语 |
| `drag` | 被拖动中与放下时触发 |
| `auto` | 智能互动开启时，每隔 9–22 秒按权重随机触发 |
| `idle_long` | 长时间无操作（约 90 秒）后触发，例如打盹 |
| `study` | 位于学习模式页面时触发（含进入学习模式与随机触发） |
| `arrive` | 宠物被应用 / 页面出现时触发 |

### 动画效果 `animation`

`none`、`float`（漂浮）、`bounce`（弹跳）、`sway`（摇摆）、`hop`（蹦跳）、`spin`（转圈）、
`pulse`（呼吸）、`shake`（抖动）、`sleep`（打盹）、`wander`（在附近漫步）、`stretch`（伸懒腰）。

引擎会按当前互动能量与上下文在已启用的动作中加权选择；多个 `auto` / `click` 动作组合可以
让宠物更丰富、更有生命力。

## SVG 矢量图要求

- 仅支持 UTF-8 编码的 `.svg`，单张 ≤ 512 KB，整个宠物包 ≤ 8 MB。
- 建议使用透明背景、正方形 `viewBox`（如 `0 0 200 200`），`<svg>` 根节点清晰描述图形。
- **安全清洗**：导入时会移除 `<script>`、`<foreignObject>`、`<iframe>`、事件属性（`on*`）、
  外链 `href` / `url(...)` 与 `@import`；只允许 `#xxx` 片段引用与 `data:image/png|jpeg|gif|webp`。
- 不支持 DTD / 实体声明；包含上述内容会导致导入失败。
- 可以按动作上传不同 SVG（待机、点击、拖动、打盹……），也可以留空使用内置形象叠加动画。

## 导入、管理与导出

- 在「设置 → 桌面宠物」点击「导入宠物」，或在接口调用 `POST /api/pet/import`（multipart 字段 `file`），
  重名标识默认拒绝，可传 `?overwrite=true` 覆盖更新。
- 宠物库支持多只宠物：点击「应用」切换当前桌宠，「关闭桌宠」隐藏桌宠；可编辑元数据、动作、
  单独上传 / 清除每个动作的 SVG，或删除自定义宠物（内置宠物不可删除）。
- 任意宠物可导出为 zip（`GET /api/pet/pets/{pet_id}/export`），用于备份或分享；
  导出文件包含 `pet.json`、`README.md` 与 `assets/*.svg`，可再次导入。

## 校验与开发套件

- 下载开发套件：`GET /api/pet/dev-kit`（含 `PET_SPEC.md`、skill 与示例宠物 `kiwi-demo`）。
- 阅读开发规范：`GET /api/pet/spec`。
