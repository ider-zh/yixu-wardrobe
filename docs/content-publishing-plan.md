# 内容发布、资源 API 与 CDN

内容维护从[穿搭制作 SOP](external-agent-sop.md)和[单品制作 SOP](product-agent-sop.md)进入。后台读取项目交付的内容，提供系统模特预览、发布验收回执与 CDN 同步操作。

## 内容入口

| 内容 | 文件与约定 |
| --- | --- |
| 初始生动穿搭与风格分类 | [content/catalog.json](../content/catalog.json)。作为基础目录保留稳定编号、单品顺序与原生动写真，历史条目沿用无发布日期。 |
| 系统模特 | [content/models.json](../content/models.json) 记录稳定 `model_id`、显示名、参考资源和可选制作 SOP，由 [resolve-model.mjs](../scripts/resolve-model.mjs) 解析。 |
| 日更 | [content/batches/](../content/batches/) 按 [batch.schema.json](../content/batch.schema.json) 追加，图存入 `assets/looks/YYYY-MM-DD/`。 |
| 基础写真修订 | [content/look-revisions.json](../content/look-revisions.json) 每个基础穿搭最多登记一个当前修订，`replaces_asset_id` 指向原生动资产。修订使用新 WebP 和资产 ID，原版仍可按资源链接访问，同步更新单品的写真引用。 |
| 画册主图 | 日更穿搭在批次的单套记录填写 `editorial_asset`。历史穿搭使用 `content/look-editorials.json`，文件包含 `schema_version: 1` 和 `editorials` 数组。每条包含 `look_id`、指向当前九宫格的 `reference_asset_id` 以及主图 `asset`。 |
| 单品 | [content/products.json](../content/products.json) 与 [products.schema.json](../content/products.schema.json)，图存入 `assets/products/`。以 `look_id`、`piece_index`、`reference_asset_id` 和 `shot_index` 精确关联当前成片。 |

画册主图使用 `assets/looks/` 下独立的公开 2:3 单帧 WebP，登记标准资源元数据。历史条目如有写真修订，以新九宫格作为主图和单品的制作参考。已有登记模特使用对应身份参考，历史未登记模特保留空值。使用已有九宫格核对人物和衣装，缺少可确认的面部参考时沿用画册的写真封面镜头。

主图上可辨认的单品在 [wardrobe-lookbook-pins.js](../wardrobe-lookbook-pins.js) 配置锚点。以主图资源 ID 和从 1 开始的单品序号关联，`[x, y]` 是从原图左上角量起的宽、高百分比。更换主图时请按新图重新定位。被遮挡或出画的单品从画册内的单品列表进入。

画册视觉配置按穿搭编号写入 [wardrobe-lookbook-designs.js](../wardrobe-lookbook-designs.js)。根据每套衣装和写真场景选择版式、标题字形、画框、背景纹理和颜色。第 112 套使用原试点样式。样式规则在 [lookbook-design.css](../lookbook-design.css)。

## 从清单到前端

- [scripts/content-lib.mjs](../scripts/content-lib.mjs) 和 [backend/content.py](../backend/content.py) 分别校验构建与服务端导入的数据。两端按清单内容生成同一 `revision`。服务端验证图片并按 SHA-256 存储，通过 SQLite 原子切换活动版本；导入失败继续提供上一个可用版本。已登记的 `asset_id` 对应固定字节。
- [scripts/build.mjs](../scripts/build.mjs) 从 [site-resources.json](../site-resources.json) 与已登记的公开资源构建 `public/`，生成 `public/catalog.js`，可直接打开 `public/index.html` 离线使用。[scripts/export-catalog.mjs](../scripts/export-catalog.mjs) 可另行导出 JSON。[app.js](../app.js) 先读取静态快照，在线时接受同版本的 `/api/content/catalog`，版本不符或请求失败时继续使用可用快照。
- 最新可索引批次决定首页封面，最近更新跳过封面并最多展示六套。批次按明确的发布时间排序，省略时取上海发布日期零点。衣橱筛选只影响列表。穿搭详情 `#look-<id>` 与收藏沿用原数字 ID，单品 `#/product/<product_id>` 使用独立的 ID 和收藏。
- `model_only: true` 允许从对应模特页浏览，排除在首页、全站穿搭列表与相关筛选、风格漫游、收藏列表、穿搭对比和批次索引之外。只有模特专属关联的单品同样从全站单品列表隐藏。完整快照、按 ID 查询和资源链接仍可公开访问。

## API、资源回源与交付

- [backend/content.py](../backend/content.py) 暴露 `/api/content/` 下的 `catalog`、`home`、`looks`、`models`、`products`、`batches`、`assets/{asset_id}` 和独立下载入口。穿搭和模特穿搭列表支持分页，穿搭及单品也支持按 ID 查询。
- [backend/cdn.py](../backend/cdn.py) 与 [backend/cdn_worker.py](../backend/cdn_worker.py) 持久化同步任务。`source_url` 始终指向项目资源；[app.js](../app.js) 在 CDN 加载失败时单次回源，项目图也不可用时展示缺图状态。[backend/content_admin.py](../backend/content_admin.py) 提供鉴权的内容版本、模特预览、同步查看、重试、核对和迁移操作。用户私有数据独立存放。
- 通用 CDN 接入由服务端私有配置指定 `upload_url`、`allowed_hosts`、`token` 和 `timeout_seconds`。上传以 HTTPS PUT 发送原始 WebP，带 `X-Asset-ID`、`X-Content-SHA256` 及可选 Bearer 凭据，响应含 `id` 和 `url`。核验拒绝重定向及重压缩结果。结果不明时可按已有远端标识重新核验，既有可用副本保留至迁移副本核验成功。
- [scripts/release.mjs](../scripts/release.mjs) 支持显式交付和授权本地观察器。开发站由 [deploy/dev-release.py](../deploy/dev-release.py) 接收 CI 通过的 `dev` 提交。发布核验看静态包、API 与图片的实际结果，回执与 CDN 状态分开查看。执行命令见[部署说明](../deploy/README.md)和[开发站说明](../deploy/dev-README.md)。
- 清单和版本回归见 [qa/regression-content.mjs](../qa/regression-content.mjs) 与 [tests/backend/test_content.py](../tests/backend/test_content.py)，资源回源见 [tests/backend/test_cdn.py](../tests/backend/test_cdn.py)。

## 七牛 S3 同步与 CDN 分发

开发与正式环境共用七牛华东一区的 `yixu` Bucket 和 `image/` 前缀。API 通过七牛 S3 HTTPS 服务管理图片，浏览器通过 `https://yixu-media.8882088.xyz` 访问通过校验的公共副本。自动同步处理活动清单上的公开写真、模特静态图、单品主图和附图。原生动图、用户上传、试穿结果和私有参考继续通过各自的既有路径交付。

图片对象使用 `image/<类别>/<asset_id>--r<版本标识>.webp` 形式的语义化键，SHA-256 保存在 S3 对象的 `sha256` metadata 中。同一字节内容通过 `image/_index/` 的共享索引复用首次登记的图片对象，页面仍各自使用清单中的名称。图片修订上传为独立对象，保留已发布图片和链接。

在 API 服务的私有状态目录放置 `YIXU_DATA_DIR/cdn-config.json`，以服务账户为所有者，权限为 0600。以下示例中的两处占位符由服务器侧私有配置替换。开发和正式环境使用各自的凭据及本地任务数据库。

```json
{
  "adapter": "qiniu-s3",
  "bucket": "yixu",
  "region": "cn-east-1",
  "endpoint_url": "https://s3.cn-east-1.qiniucs.com",
  "cdn_base_url": "https://yixu-media.8882088.xyz",
  "prefix": "image",
  "access_key": "<服务器侧 Access Key>",
  "secret_key": "<服务器侧 Secret Key>",
  "timeout_seconds": 20,
  "writer": false,
  "upload_enabled": false,
  "conditional_writes": false
}
```

1. 原子安装私有配置后重启相应 API，在后台的 Bucket 同步区核对 Bucket、区域和前缀。管理员可手动检查 Bucket 连接，检查只发送 S3 `HeadBucket` 请求。启用写入的环境会自动补齐活动清单，后续发布自动排入新增和修订。共享 Bucket 初期只在一个环境设置 `writer: true`，另一个环境等待并复用对象。凭据需能读取对象 metadata 并区分对象缺失和权限错误。写入环境还需具备对象写入权限。启用双写前，先在七牛实测同一键的并发 `If-None-Match: *` 请求只有一个成功，且内容可核验，再在两个环境启用 `conditional_writes`。
2. 七牛加速域名的域名解析与证书就绪后，从真实访问网络验证 HTTPS 和图片。随后在后台手动发起已上传图片的校验。校验读取 CDN 实际图片，检查 WebP 格式、尺寸、字节数及 SHA-256。校验失败时保留同源交付，问题排除后可再次手动发起。
3. 核对校验结果后，在后台启用 CDN 分发。公开 API 仅返回符合当前版本且通过校验的 CDN 地址，并保留 `source_url`。新同步图片也需要管理员发起校验后才启用。需要全站切回项目图时，在后台暂停 CDN 分发，保留上传和校验记录。分别核对后台状态、公开 API 地址和浏览器回源。

后台可按状态筛选当前发布清单的任务并翻页，查看已确认的 Bucket 对象、等待共享对象和失败记录。任务统计反映衣序同步队列，多个任务可能复用同一个对象。示例配置让同步初始处于暂停状态，管理员可在后台启用。暂停同步后，已认领的任务可以完成，待处理任务保留在队列中，管理员仍可校验已上传图片并控制 CDN 分发。恢复同步后，队列自动继续。明确失败的任务可单独或批量重新排队，结果未知的任务通过校验操作核对。
