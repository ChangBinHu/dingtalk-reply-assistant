# 钉小助 App 图标

`app-icon.png` 为用户确认的蓝色机器人与对话气泡原始图稿。
`AppIcon.icns` 包含 macOS 使用的 16～1024 像素图标，供本机应用和分发包共用。

仅做尺寸与格式转换，保持原图设计。更新原稿后，在 macOS 运行：

```sh
python3 scripts/build_icon.py
```

应用构建时复制图标并通过 `CFBundleIconFile` 引用；不改变 Bundle ID、签名身份或数据目录。
