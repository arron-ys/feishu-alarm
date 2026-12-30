# Feishu Alarm · 飞书闹钟

这是一个 macOS 闹钟应用。到设定时间后，它通过 USB 和 ADB 点亮已授权的手机、打开飞书、等待、关闭飞书并熄屏。手动或定时运行都会尝试在本机保留现场截图，并支持可选的执行报告。

## 运行前

1. 安装支持 Tkinter 的 [Python 3.11](https://www.python.org/downloads/macos/)（启动器使用 python.org 的标准安装路径），并在项目根目录安装 Pillow：

   ```sh
   /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 -m pip install -r alarm_app/requirements.txt
   ```

2. 从 [Android 开发者网站](https://developer.android.com/tools/releases/platform-tools)获取 macOS 版 Platform-Tools，解压到 `tools/platform-tools/`。也可以使用已安装在 PATH 中的 ADB。
3. 用 USB 数据线连接一台已安装飞书的手机，在手机端开启 USB 调试并只授权你信任的 Mac。当前动作是在华为 P50E、HarmonyOS 4.2、无锁屏密码的条件下验证的；其他机型与设置需单独验证。
4. 双击 `飞书闹钟.app` 或 `打开飞书闹钟.command`。到点时 Mac 需要保持唤醒、后台任务在运行、手机仍通过 USB 连接。

添加或编辑闹钟时，可单独设置每条重复闹钟的时间浮动。新增默认 ±5 分钟，也可关闭或选择其他范围。原有闹钟沿用升级前的设置，具体规则见[随机时间浮动](说明/定时动作说明.md#随机时间浮动)。

执行报告默认关闭。启用后，手动和定时任务成功或失败都会尝试通过 macOS Mail 提交一封报告。两张有效验证图即使画面相同也各附一张，异常时可附现场图，无图时发送纯文字。启用时需填写收件邮箱，并配置 Mail 及所需的自动化权限。文档中的 `alarm@example.com` 仅为示例。

识别「假勤」打卡提示和小窗按钮时使用 Mac 本地 Vision。需要可用的 Swift 工具链（Xcode 或命令行工具）。无法识别时仍会执行收尾并按设置提交报告，未知弹窗不会自动点击。

## 文档与本机数据

Git 仓库包含产品设计稿、界面素材和应用图标。手机运行截图、原始日志、本机实验日记、闹钟和邮箱配置仅保存在本机。应用不会自动清理截图和日志。

- [使用说明与排障](说明/定时动作说明.md)
- [产品设计与 UI 定稿](docs/product/README.md)
- [已知问题](docs/产品缺陷和不完美的地方.md)

## 测试

在有图形会话的 Mac 上运行：

```sh
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 -m unittest discover -s tests -v
```

测试使用临时数据和 ADB、Mail 替身，不操作真实手机或发送邮件。
