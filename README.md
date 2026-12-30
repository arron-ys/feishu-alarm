# Feishu Alarm · 飞书闹钟

飞书闹钟支持 macOS，另有 Windows 11 x64 预览版。到设定时间后，它通过 USB 和 ADB 点亮已授权的手机、打开飞书、等待、关闭飞书并熄屏。手动或定时运行都会尝试在本机保留现场截图，并支持可选的执行报告。

## Windows 11 x64 预览版下载

**[登录 GitHub 后下载安装版和免安装版（同一个 ZIP）](https://github.com/arron-ys/feishu-alarm/actions/runs/52675526661/artifacts/18210181244)** · [查看这次构建](https://github.com/arron-ys/feishu-alarm/actions/runs/52675526661)

目前还没有发布正式版，首页右侧的 **Releases** 为空。预览包放在 **Actions** 里。绿色 **Code → Download ZIP** 下载的是源代码。

### 从仓库首页找到安装包

1. 登录 GitHub，在仓库首页顶部点击 **Actions**。
2. 用 **Branch** 筛选 `feature/windows-preview`，也可以直接打开 [Windows 构建列表](https://github.com/arron-ys/feishu-alarm/actions?query=branch%3Afeature%2Fwindows-preview)。
3. 点击带绿色对勾的构建标题。0.1.0 预览版对应提交 `0fbe160`，标题以「修正 Windows 凭据写入类型」开头。
4. 在 **Summary** 页面滚到下方的 **Artifacts**，点击 **Feishu-Alarm-windows-x64-preview** 下载。解压下载的 ZIP，就能看到下面三个文件。

| 文件 | 怎么用 |
| --- | --- |
| `Feishu-Alarm-0.1.0-preview-windows-x64-setup.exe` | **推荐安装版**，双击后按提示安装 |
| `Feishu-Alarm-0.1.0-preview-windows-x64.zip` | 免安装版，完整解压到固定目录后双击 `FeishuAlarm.exe` |
| `SHA256SUMS.txt` | 用于核对两个文件的 SHA-256 校验值 |

预览包保留 14 天。上方链接预计于北京时间 2027 年 1 月 13 日 12:04 到期。若显示 **Expired**，请回到构建列表找更新且仍有下载文件的成功记录。若全部过期，需等待重新构建。

### 首次启动

两种版本任选一种，均无需安装 Python。打开「设置 → 设备与后台」，选择已完整解压的 [Windows Platform-Tools](https://developer.android.com/tools/releases/platform-tools) 目录。用 USB 连接手机，开启 USB 调试并授权这台电脑。定时运行期间请保持 Windows 已登录、电脑唤醒、手机连接。

预览包尚未签名，请用随包的 `SHA256SUMS.txt` 核对文件。Windows 连接真实手机的完整流程仍待验证。Mac 上的闹钟不会自动同步。请先用临时闹钟测试，避免两台电脑重复执行同一任务。

定时任务按电脑本地时间执行。安装版和免安装版共用当前 Windows 账户的数据。邮箱设置、后台暂停与恢复、升级和卸载请看 [Windows 使用说明](说明/定时动作说明.md#windows-预览版)。

## macOS 运行前

1. 安装支持 Tkinter 的 [Python 3.11](https://www.python.org/downloads/macos/)（启动器使用 python.org 的标准安装路径），并在项目根目录安装 Pillow：

   ```sh
   /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 -m pip install -r alarm_app/requirements.txt
   ```

2. 从 [Android 开发者网站](https://developer.android.com/tools/releases/platform-tools)获取 macOS 版 Platform-Tools，解压到 `tools/platform-tools/`。也可以使用已安装在 PATH 中的 ADB。
3. 用 USB 数据线连接一台已安装飞书的手机，在手机端开启 USB 调试并只授权你信任的 Mac。当前动作是在华为 P50E、HarmonyOS 4.2、无锁屏密码的条件下验证的；其他机型与设置需单独验证。
4. 双击 `飞书闹钟.app` 或 `打开飞书闹钟.command`。到点时 Mac 需要保持唤醒、后台任务在运行、手机仍通过 USB 连接。

添加或编辑闹钟时，可单独设置每条重复闹钟的时间浮动。新增默认 ±5 分钟，也可关闭或选择其他范围。原有闹钟沿用升级前的设置，具体规则见[随机时间浮动](说明/定时动作说明.md#随机时间浮动)。

执行报告默认关闭。启用后，手动和定时任务成功或失败都会尝试通过 macOS Mail 提交一封报告。两张有效验证图即使画面相同也各附一张，异常时可附现场图，无图时发送纯文字。启用时需填写收件邮箱，并配置 Mail 及所需的自动化权限。文档中的 `alarm@example.com` 仅为示例。

macOS 识别「假勤」打卡提示和小窗按钮时使用本地 Vision。需要可用的 Swift 工具链（Xcode 或命令行工具）。无法识别时仍会执行收尾并按设置提交报告，未知弹窗不会自动点击。

## 文档与本机数据

Git 仓库包含产品设计稿、界面素材和应用图标。手机运行截图、原始日志、本机实验日记、闹钟和邮箱配置仅保存在本机。应用不会自动清理截图和日志。

- [使用说明与排障](说明/定时动作说明.md)
- [产品设计与 UI 定稿](docs/product/README.md)
- [已知问题](docs/产品缺陷和不完美的地方.md)

## 测试

在有图形会话的 Mac 上运行以下测试。

```sh
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 -m unittest discover -s tests -v
```

测试使用临时数据和 ADB、Mail 替身，不操作真实手机或发送邮件。


Windows 源码入口为 `windows_main.py`。安装依赖、构建和验收命令见 [Windows 工作流](.github/workflows/windows-preview.yml)。系统定时集成检查仅在临时 Windows 构建机上运行。手动执行或测试时请勿将本机数据放进源码目录提交。
