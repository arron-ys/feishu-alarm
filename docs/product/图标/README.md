# 应用图标 · 极光折带

![飞书闹钟应用图标](AppIcon.iconset/icon_256x256.png)

定稿为小飞机形的「极光折带」：深靛蓝圆角底、冰青与淡紫折面。此图形用于 macOS 的应用图标；窗口内的莫比乌斯环插画保持不变。

- [矢量母稿](极光折带.svg)
- [macOS 图标尺寸集](AppIcon.iconset/)：16、32、128、256、512 pt，各一份 1× 和 2×，保留透明边缘。
- 系统图标：`飞书闹钟.app/Contents/Resources/AppIcon.icns`。
- 运行时图标：`飞书闹钟.app/Contents/Resources/AppIcon.png`，与尺寸集中的 512 px PNG 一致。

修改母稿后，在项目根目录用安装了 Pillow 的 Python 3.11 重新生成尺寸集及应用资源：

```sh
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3 scripts/build-app-icon.py
```
