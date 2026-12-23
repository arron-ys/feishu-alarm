# Feishu Alarm · 飞书闹钟

这是一个 macOS 闹钟应用。到设定时间后，它通过 USB 和 ADB 点亮已授权的手机、打开飞书、等待、关闭飞书并熄屏。应用也支持手动执行和可选的截图验证。

## 运行前

1. 安装支持 Tkinter 的 [Python 3.11](https://www.python.org/downloads/macos/)（启动器使用 python.org 的标准安装路径），并在项目根目录安装 Pillow：

   ```sh
   /Library/Frameworks/Python.framework/Versions/3.11/bin/python3 -m pip install -r alarm_app/requirements.txt
   ```

2. 从 [Android 开发者网站](https://developer.android.com/tools/releases/platform-tools)获取 macOS 版 Platform-Tools，解压到 `tools/platform-tools/`。也可以使用已安装在 PATH 中的 ADB。
3. 用 USB 数据线连接一台已安装飞书的手机，在手机端开启 USB 调试并只授权你信任的 Mac。当前动作是在华为 P50E、HarmonyOS 4.2、无锁屏密码的条件下验证的；其他机型与设置需单独验证。
4. 双击 `飞书闹钟.app` 或 `打开飞书闹钟.command`。到点时 Mac 需要保持唤醒、后台任务在运行、手机仍通过 USB 连接。

截图和运行日志只保存在本机。邮件验证默认关闭；启用时需自行填写收件邮箱，并配置 macOS Mail 及所需的自动化权限。文档中的 `alarm@example.com` 仅为示例，应用不会把它用作默认收件地址。实际邮箱保存在本机的 `data/settings.json`，不纳入 Git。截图可能含私人内容。

- [使用说明与排障](说明/定时动作说明.md)
- [产品设计与 UI 定稿](docs/product/README.md)

## 测试

在有图形会话的 Mac 上运行：

```sh
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 -m unittest discover -s tests -v
```

测试使用临时数据和 ADB、Mail 替身，不操作真实手机或发送邮件。
