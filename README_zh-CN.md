# Galaxy Watch BakaSU boot 云端构建

[English](README.md) | 简体中文

本项目使用 GitHub Actions 为 Galaxy Watch 构建集成 BakaSU 的 boot 镜像，用于获取 Galaxy Watch 的 ROOT。输入匹配的三星原厂 boot 镜像和三星内核源码包，云端编译内核并生成可刷写的产物。

项目只构建 boot 分区，不打包完整固件，不解锁手表，也不会自动刷机。必须使用同型号、地区、存储容量、蓝牙/LTE 版本和固件对应的原厂 boot 与源码。

详细说明见[源码查找](docs/SOURCE-LOOKUP.md)、[构建细节](docs/BUILD.md)、[Galaxy Watch 6](docs/GW6.md)和[Galaxy Watch 8](docs/GW8.md)。Galaxy Watch 7 使用相同的基本流程。

## 使用方法

### 1. Fork 项目

将本项目 Fork 到自己的 GitHub 账户。Actions 运行和仓库 Secrets 都要在你的 Fork 中完成。如果 GitHub 提示为 Fork 启用 Actions，请按提示启用。

### 2. 配置签名密钥

普通构建使用 AVB `SHA256_RSA4096` 密钥签名。在 **Settings -> Secrets and variables -> Actions -> Secrets -> New repository secret** 新建：

```text
Name: AVB_PRIVATE_KEY_B64
Value: 未加密 RSA-4096 PEM 私钥的 Base64 文本
```

也可以使用[签名密钥生成页面](https://gohj99.github.io/galaxy-watch-bakasu-boot-build/)，在浏览器中生成 RSA-4096 密钥，然后将生成的私钥 Base64 文本填入 `AVB_PRIVATE_KEY_B64`。

可使用英文版中的 PowerShell 命令生成密钥并复制 Base64。将完整文本粘贴到 `AVB_PRIVATE_KEY_B64`。不要把 PEM 文件或 Base64 提交到仓库。未勾选不签名选项时必须配置此 Secret。

### 3. 查找三星源码直链

打开 **Actions -> Find Samsung source links -> Run workflow**，填写：

| 输入 | 示例 |
| --- | --- |
| `model` | `SM-L315F` |
| `firmware` | `L315FXXS3BZF4` |
| `archive_item` | 可选，例如 `14120` 或三星开源归档链接 |

打开生成的 **Summary**。只有显示依赖解析完整时，才复制其中完整的 `source_urls`。链接使用英文分号分隔，并已按完整基础包、型号适配包、固件更新包排序。解析成功时还会上传 `source-urls.txt`。

### 4. 运行编译

选择与你的手表对应的 workflow：

- **Build Galaxy Watch 6 BakaSU boot**
- **Build Galaxy Watch 7 BakaSU boot**
- **Build Galaxy Watch 8 BakaSU boot**
- 更多设备会在后续适配

点击 **Run workflow** 并填写：

| 输入 | 填写内容 |
| --- | --- |
| `boot_url` | 匹配的原厂 boot 直链（`.img`、`.img.lz4` 或 `.img.gz`） |
| `source_urls` | 第 3 步复制的分号分隔链接 |
| `bakasu_repository` | 可选；留空使用官方 BakaSU 仓库 |
| `bakasu_ref` | 可选；填写 commit、分支或 tag。留空使用所选仓库默认分支 |
| `unsigned` | 普通签名构建保持未勾选。勾选后为**不签名（不推荐且可能失败且不完整）：仅输出 `boot-unsign.img`，未勾选时必须配置 `AVB_PRIVATE_KEY_B64`（详见 README）** |
| `toolchain_url` | 可选 Clang 工具链直链；留空自动选择 |

源码链接必须是无需登录即可下载的直链。预览页和需要登录的链接会失败。第一个源码包必须包含完整内核树，后续源码包按填写顺序覆盖。

### 5. 下载构建产物

签名构建成功后，在该次运行的 **Artifacts** 中下载名称以此开头的文件：

```text
AP_YYYYMMDD_HHMMSS.tar.md5
```

GitHub 下载后会得到 `AP_YYYYMMDD_HHMMSS.tar.md5.zip`。解压一次，得到最终的 `AP_YYYYMMDD_HHMMSS.tar.md5` 文件。

勾选不签名不会生成 AP 归档，只会发布 `boot-unsign.img`。

### 6. 使用 Brokkr 刷入

下载并安装 [Brokkr Flash](https://github.com/Gabriel2392/brokkr-flash)，电脑端和安卓端均可。通过无线连接 Galaxy Watch，并让手表进入 **Wireless Download Mode**。

在 Brokkr 的 **AP** 选项中选择解压出的文件，刷入后重启手表。

### 7. 安装 BakaSU 管理器

安装官方 BakaSU 手机管理器和手表管理器：

- [BakaSU 手机管理器](https://github.com/gohj99/galaxy-watch-bakasu-boot-build/releases/tag/BakaSU_v4.2.0-rc3_35259)
- [BakaSU 手表管理器](https://github.com/gohj99/galaxy-watch-bakasu-boot-build/releases/tag/BakaSU-Wear)

手机管理器必须安装，只安装手表版不会工作。安装两个管理器后，在手机管理器中授权手表管理器为动态管理器。

## 工作流会做什么

- 从原厂 boot 读取内核配置、版本、三星尾部和公开模块证书。
- 按顺序合并三星源码包并集成 BakaSU。
- 使用匹配的 Clang 编译 ARM64 内核和模块。
- 验证内核版本、镜像布局、三星尾部、模块信任和输出大小。
- 普通构建生成签名的 `boot.img`、`boot.img.lz4` 和 `AP_*.tar.md5`，同时包含 `boot-unsign.img`。
- 不签名构建只生成 `boot-unsign.img`，保留三星尾部，其余空间补零。

本地签名只能证明镜像内容与自己的密钥匹配，不会更新三星生产签名的 `vbmeta`，也不会让三星信任该密钥。编译成功不代表设备一定能启动、模块一定能加载或 ROOT 一定可用。

## 许可证

原创脚本、工作流、测试和文档使用 [GNU GPL v3](LICENSE)。`scripts/avbtool.py` 保留 AOSP MIT 许可证，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
