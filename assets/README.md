# 钉小助 App 图标

`app-icon.png` 为用户确认的蓝色机器人与对话气泡原始图稿。
`AppIcon.icns` 包含 macOS 使用的 16～1024 像素图标，供本机应用和分发包共用。

仅做尺寸与格式转换，保持原图设计。更新原稿后，在 macOS 运行：

```sh
python3 scripts/build_icon.py
```

应用构建时复制图标并通过 `CFBundleIconFile` 引用；不改变 Bundle ID、签名身份或数据目录。

## 悬浮小人

`DingOrbit.png` 是钉小助的透明像素动画图集，使用 hatch-pet 制作。每格 192 × 208 像素，8 列 9 行，按待机、右跑、左跑、挥手、跳跃、失败、等待、原地跑、思考排列。胸前符号有方向，左右跑使用独立帧。悬浮窗按当前帧透明度判断点击区域。更换资源后可运行 `python3 scripts/floating.py test` 验证。
