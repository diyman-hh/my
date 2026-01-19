#!/usr/bin/env python3
"""
ECWDA 控制中心 - 统一工具
集成屏幕镜像、脚本生成器、触摸轨迹可视化和操作日志

功能：
1. 实时屏幕镜像（低延迟）
2. 鼠标点击/滑动控制
3. 真机触摸事件监听与轨迹显示
4. 脚本录制与回放
5. 操作日志窗口
6. USB 自动检测与优先连接
"""

import sys
import os
import threading
import time
import base64
import json
import requests
import subprocess
from io import BytesIO
from typing import Optional, List, Tuple, Dict
from datetime import datetime
from collections import deque

try:
    from PyQt5.QtWidgets import (
        QApplication, QMainWindow, QWidget, QLabel, QVBoxLayout, QHBoxLayout,
        QPushButton, QLineEdit, QTextEdit, QSlider, QSizePolicy, QSplitter,
        QGroupBox, QMessageBox, QScrollArea, QFrame, QTabWidget, QShortcut,
        QComboBox, QSpinBox, QCheckBox, QFileDialog, QInputDialog
    )
    from PyQt5.QtCore import Qt, QThread, pyqtSignal, QPoint, QTimer, QRect, QSize
    from PyQt5.QtGui import (
        QImage, QPixmap, QPainter, QMouseEvent, QPen, QColor, QBrush,
        QPalette, QKeySequence, QFont
    )
except ImportError:
    print("需要安装 PyQt5: pip3 install PyQt5")
    sys.exit(1)

try:
    from PIL import Image
except ImportError:
    print("需要安装 Pillow: pip3 install Pillow")
    sys.exit(1)


# ========== USB 设备管理 ==========

TIDEVICE_PATH = "/Users/hh/Library/Python/3.9/bin/tidevice"

def check_usb_device() -> Optional[Dict]:
    """检查是否有 USB 连接的 iOS 设备"""
    try:
        result = subprocess.run(
            [TIDEVICE_PATH, "list", "--json"],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0:
            devices = json.loads(result.stdout)
            for dev in devices:
                # tidevice 使用小写字段名
                if dev.get("conn_type") == "usb":
                    return {
                        "udid": dev.get("udid"),
                        "name": dev.get("name"),
                        "model": dev.get("market_name"),
                        "ios": dev.get("product_version")
                    }
    except Exception as e:
        print(f"[USB] 检测失败: {e}")
    return None


class USBRelayManager:
    """USB 转发管理器"""
    def __init__(self, local_port: int = 8100, remote_port: int = 8100):
        self.local_port = local_port
        self.remote_port = remote_port
        self.process: Optional[subprocess.Popen] = None
        self.is_running = False
    
    def start(self, udid: Optional[str] = None) -> bool:
        """启动 USB 转发"""
        if self.is_running:
            return True
        
        try:
            cmd = [TIDEVICE_PATH, "relay", str(self.local_port), str(self.remote_port)]
            if udid:
                cmd = [TIDEVICE_PATH, "-u", udid, "relay", str(self.local_port), str(self.remote_port)]
            
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )
            time.sleep(1)  # 等待启动
            
            if self.process.poll() is None:
                self.is_running = True
                print(f"[USB] 转发已启动: localhost:{self.local_port} -> device:{self.remote_port}")
                return True
            else:
                print(f"[USB] 转发启动失败")
                return False
        except Exception as e:
            print(f"[USB] 转发异常: {e}")
            return False
    
    def stop(self):
        """停止 USB 转发"""
        if self.process:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except:
                self.process.kill()
            self.process = None
        self.is_running = False
        print("[USB] 转发已停止")


class TouchTrail:
    """触摸轨迹数据"""
    def __init__(self, start_x: int, start_y: int, is_device: bool = False):
        self.points = [(start_x, start_y)]
        self.is_device = is_device  # 是否为设备触摸（vs 控制端操作）
        self.timestamp = time.time()
        self.finished = False
    
    def add_point(self, x: int, y: int):
        self.points.append((x, y))
    
    def finish(self):
        self.finished = True


class ScreenshotThread(QThread):
    """高频截图线程 - 极速优化版"""
    frame_ready = pyqtSignal(QImage, int, int)
    error_signal = pyqtSignal(str)
    fps_signal = pyqtSignal(float)
    latency_signal = pyqtSignal(int)
    
    def __init__(self, wda_url: str):
        super().__init__()
        self.wda_url = wda_url
        self.running = False
        self.interval = 0.02  # 20ms = 50fps 理论最大
        self._last_fps_time = time.time()
        self._frame_count = 0
    
    def set_interval(self, interval: float):
        self.interval = max(0.016, interval)  # 最快 60fps
    
    def run(self):
        self.running = True
        screenshot_url = f"{self.wda_url}/screenshot"
        
        # 极致优化的 HTTP 连接
        session = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=2,
            pool_maxsize=2,
            max_retries=0
        )
        session.mount('http://', adapter)
        
        # 预热连接
        try:
            session.get(f"{self.wda_url}/status", timeout=1)
        except:
            pass
        
        last_frame_time = 0
        
        while self.running:
            start_time = time.time()
            
            # 帧率限制
            elapsed_since_last = start_time - last_frame_time
            if elapsed_since_last < self.interval:
                time.sleep(self.interval - elapsed_since_last)
                start_time = time.time()
            
            try:
                resp = session.get(screenshot_url, timeout=1.5)
                if resp.status_code != 200:
                    continue
                
                # 直接获取 JSON
                data = resp.json()
                img_data = data.get("value")
                if not img_data:
                    continue
                
                # 快速解码
                img_bytes = base64.b64decode(img_data)
                
                # 使用 PIL 快速加载
                img = Image.open(BytesIO(img_bytes))
                width, height = img.size
                
                # 转换为 RGB（如果需要）
                if img.mode == "RGBA":
                    img = img.convert("RGB")
                elif img.mode != "RGB":
                    img = img.convert("RGB")
                
                # 获取原始字节
                raw_data = img.tobytes("raw", "RGB")
                
                # 创建 QImage
                qimg = QImage(raw_data, width, height, width * 3, QImage.Format_RGB888)
                
                last_frame_time = time.time()
                latency_ms = int((last_frame_time - start_time) * 1000)
                self.latency_signal.emit(latency_ms)
                
                # 发送副本避免内存问题
                self.frame_ready.emit(qimg.copy(), width, height)
                
                self._frame_count += 1
                if last_frame_time - self._last_fps_time >= 1.0:
                    fps = self._frame_count / (last_frame_time - self._last_fps_time)
                    self.fps_signal.emit(fps)
                    self._frame_count = 0
                    self._last_fps_time = last_frame_time
                
            except requests.exceptions.Timeout:
                continue
            except Exception as e:
                if self.running:
                    self.error_signal.emit(str(e)[:50])
                time.sleep(0.05)
    
    def stop(self):
        self.running = False


class ScreenCanvas(QLabel):
    """带轨迹绘制的屏幕显示控件"""
    click_signal = pyqtSignal(int, int)
    drag_signal = pyqtSignal(int, int, int, int)
    coord_signal = pyqtSignal(int, int)
    right_click_signal = pyqtSignal(int, int)
    
    def __init__(self):
        super().__init__()
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(300, 500)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setStyleSheet("background-color: #1a1a2e; border: 1px solid #333;")
        self.setMouseTracking(True)
        
        self._image_size = None
        self._current_frame = None
        self._drag_start = None
        self._is_dragging = False
        
        # 触摸轨迹
        self._trails: List[TouchTrail] = []
        self._max_trails = 10
        self._current_trail: Optional[TouchTrail] = None
        
        # 设备触摸点
        self._device_touches: List[Tuple[int, int, float, str]] = []
        
        # 性能优化
        self._last_size = None
        self._skip_trails = True  # 跳过轨迹绘制以提升性能
    
    def set_image(self, qimg: QImage, dev_width: int, dev_height: int):
        self._image_size = (dev_width, dev_height)
        self._current_frame = qimg
        self._update_display_fast()
    
    def add_device_touch(self, x: int, y: int, touch_type: str):
        """添加设备触摸点"""
        now = time.time()
        self._device_touches.append((x, y, now, touch_type))
        if len(self._device_touches) > 20:
            self._device_touches = self._device_touches[-20:]
    
    def _update_display_fast(self):
        """极速显示 - 跳过复杂渲染"""
        if not self._current_frame:
            return
        
        # 使用快速缩放而非平滑缩放
        current_size = self.size()
        scaled = self._current_frame.scaled(
            current_size, 
            Qt.KeepAspectRatio, 
            Qt.FastTransformation  # 关键：快速缩放
        )
        
        # 直接设置 pixmap，不做轨迹绘制
        self.setPixmap(QPixmap.fromImage(scaled))
    
    def _update_display(self):
        """完整显示 - 包含轨迹（仅在需要时调用）"""
        if not self._current_frame:
            return
        
        scaled = self._current_frame.scaled(
            self.size(), Qt.KeepAspectRatio, Qt.FastTransformation
        )
        pixmap = QPixmap.fromImage(scaled)
        
        # 只有在有轨迹时才绑定 painter
        if self._trails or self._device_touches:
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.Antialiasing, False)  # 关闭抗锯齿提升性能
            
            # 绘制控制端操作轨迹 (蓝色)
            for trail in self._trails[-5:]:  # 最多显示5条
                if len(trail.points) < 2:
                    continue
                pen = QPen(QColor(0, 150, 255, 150))
                pen.setWidth(2)
                painter.setPen(pen)
                
                points = trail.points[-20:]  # 只画最近20个点
                for i in range(1, len(points)):
                    p1 = self._device_to_widget(points[i-1][0], points[i-1][1], pixmap.size())
                    p2 = self._device_to_widget(points[i][0], points[i][1], pixmap.size())
                    if p1 and p2:
                        painter.drawLine(p1[0], p1[1], p2[0], p2[1])
            
            # 绘制最新的设备触摸点
            if self._device_touches:
                latest = self._device_touches[-1]
                x, y, ts, ttype = latest
                pos = self._device_to_widget(x, y, pixmap.size())
                if pos:
                    painter.setBrush(QBrush(QColor(0, 255, 0, 200)))
                    painter.setPen(Qt.NoPen)
                    painter.drawEllipse(pos[0] - 8, pos[1] - 8, 16, 16)
            
            painter.end()
        
        self.setPixmap(pixmap)
    
    def _device_to_widget(self, dev_x: int, dev_y: int, pix_size: QSize) -> Optional[Tuple[int, int]]:
        """设备坐标转换为 widget 坐标 (相对于 pixmap)"""
        if not self._image_size:
            return None
        
        pix_x = int(dev_x * pix_size.width() / self._image_size[0])
        pix_y = int(dev_y * pix_size.height() / self._image_size[1])
        return (pix_x, pix_y)
    
    def _widget_to_device(self, pos: QPoint) -> Optional[Tuple[int, int]]:
        """widget 坐标转换为设备坐标"""
        if not self._image_size or not self.pixmap():
            return None
        
        pix = self.pixmap()
        label_w, label_h = self.width(), self.height()
        pix_w, pix_h = pix.width(), pix.height()
        
        offset_x = (label_w - pix_w) // 2
        offset_y = (label_h - pix_h) // 2
        
        rel_x = pos.x() - offset_x
        rel_y = pos.y() - offset_y
        
        if rel_x < 0 or rel_y < 0 or rel_x >= pix_w or rel_y >= pix_h:
            return None
        
        dev_x = int(rel_x * self._image_size[0] / pix_w)
        dev_y = int(rel_y * self._image_size[1] / pix_h)
        
        return (dev_x, dev_y)
    
    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            coord = self._widget_to_device(event.pos())
            if coord:
                self._drag_start = event.pos()
                self._is_dragging = False
                self._current_trail = TouchTrail(coord[0], coord[1], is_device=False)
                self._trails.append(self._current_trail)
        elif event.button() == Qt.RightButton:
            coord = self._widget_to_device(event.pos())
            if coord:
                self.right_click_signal.emit(coord[0], coord[1])
    
    def mouseMoveEvent(self, event: QMouseEvent):
        coord = self._widget_to_device(event.pos())
        if coord:
            self.coord_signal.emit(coord[0], coord[1])
        
        if self._drag_start:
            dx = abs(event.pos().x() - self._drag_start.x())
            dy = abs(event.pos().y() - self._drag_start.y())
            if dx > 10 or dy > 10:
                self._is_dragging = True
            
            if self._current_trail and coord:
                self._current_trail.add_point(coord[0], coord[1])
                self._update_display()
    
    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton and self._drag_start:
            end_pos = event.pos()
            start_coord = self._widget_to_device(self._drag_start)
            end_coord = self._widget_to_device(end_pos)
            
            if self._current_trail:
                self._current_trail.finish()
            
            if start_coord and end_coord:
                if self._is_dragging:
                    self.drag_signal.emit(start_coord[0], start_coord[1],
                                         end_coord[0], end_coord[1])
                else:
                    self.click_signal.emit(start_coord[0], start_coord[1])
            
            self._drag_start = None
            self._is_dragging = False
            self._current_trail = None


class OperationLog:
    """操作日志条目"""
    def __init__(self, op_type: str, details: str, source: str = "control"):
        self.timestamp = datetime.now()
        self.op_type = op_type
        self.details = details
        self.source = source  # "control" 或 "device"
    
    def to_string(self) -> str:
        time_str = self.timestamp.strftime("%H:%M:%S.%f")[:-3]
        icon = "🖱️" if self.source == "control" else "👆"
        return f"[{time_str}] {icon} {self.op_type}: {self.details}"


class ControlCenter(QMainWindow):
    """控制中心主窗口"""
    
    def __init__(self):
        super().__init__()
        self.setWindowTitle("ECWDA 控制中心")
        self.setGeometry(100, 100, 1400, 900)
        
        self.wda_url = ""
        self.session_id = None
        self.stream_thread = None
        self.is_connected = False
        self.is_recording = False
        self.is_touch_monitoring = False
        
        # 屏幕缩放因子 (截图像素 / WDA 点)
        self.screen_scale = 2.0  # 默认 @2x，会在连接时自动检测
        self.wda_width = 375
        self.wda_height = 667
        
        # USB 管理
        self.usb_relay = USBRelayManager()
        self.usb_device = None
        self.using_usb = False
        
        # 操作日志
        self.operation_logs: List[OperationLog] = []
        self.max_logs = 500
        
        # 录制的脚本
        self.recorded_actions = []
        
        # API 测试状态
        self.pick_mode = None  # "coord" 或 "color"
        self.template_image_data = None  # Base64 模板图片
        
        self._setup_ui()
        self._setup_timers()
        self._check_usb_on_start()
    
    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setSpacing(10)
        main_layout.setContentsMargins(10, 10, 10, 10)
        
        # === 左侧：屏幕区域 ===
        left_panel = QVBoxLayout()
        
        # USB 状态栏
        usb_layout = QHBoxLayout()
        self.usb_status_label = QLabel("🔌 USB: 检测中...")
        self.usb_status_label.setStyleSheet("color: #888;")
        usb_layout.addWidget(self.usb_status_label)
        
        self.usb_auto_cb = QCheckBox("USB 优先")
        self.usb_auto_cb.setChecked(True)
        self.usb_auto_cb.setToolTip("检测到 USB 连接时自动使用 USB 转发")
        usb_layout.addWidget(self.usb_auto_cb)
        usb_layout.addStretch()
        left_panel.addLayout(usb_layout)
        
        # 连接区域
        conn_layout = QHBoxLayout()
        self.url_input = QLineEdit()
        self.url_input.setPlaceholderText("WDA 地址，如 http://192.168.1.100:8100")
        self.url_input.setText("http://192.168.110.171:8100")
        conn_layout.addWidget(self.url_input)
        
        self.connect_btn = QPushButton("🔗 连接")
        self.connect_btn.clicked.connect(self._toggle_connection)
        conn_layout.addWidget(self.connect_btn)
        left_panel.addLayout(conn_layout)
        
        # 状态栏
        status_layout = QHBoxLayout()
        self.status_label = QLabel("未连接")
        self.status_label.setStyleSheet("color: #888;")
        status_layout.addWidget(self.status_label)
        
        self.fps_label = QLabel("FPS: --")
        self.fps_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
        status_layout.addWidget(self.fps_label)
        
        self.latency_label = QLabel("延迟: --")
        self.latency_label.setStyleSheet("color: #FF9800; font-weight: bold;")
        status_layout.addWidget(self.latency_label)
        status_layout.addStretch()
        
        # 帧率控制
        status_layout.addWidget(QLabel("帧率:"))
        self.fps_slider = QSlider(Qt.Horizontal)
        self.fps_slider.setRange(5, 30)
        self.fps_slider.setValue(20)  # 默认更高帧率
        self.fps_slider.setFixedWidth(80)
        self.fps_slider.valueChanged.connect(self._on_fps_change)
        status_layout.addWidget(self.fps_slider)
        self.fps_target_label = QLabel("20")
        status_layout.addWidget(self.fps_target_label)
        left_panel.addLayout(status_layout)
        
        # 屏幕画布
        self.screen_canvas = ScreenCanvas()
        self.screen_canvas.click_signal.connect(self._on_click)
        self.screen_canvas.drag_signal.connect(self._on_drag)
        self.screen_canvas.coord_signal.connect(self._on_coord)
        self.screen_canvas.right_click_signal.connect(self._on_right_click)
        left_panel.addWidget(self.screen_canvas, 1)
        
        # 坐标显示
        coord_layout = QHBoxLayout()
        self.coord_label = QLabel("坐标: (-, -)")
        self.coord_label.setStyleSheet("color: #FFD700; font-size: 14px; font-weight: bold;")
        coord_layout.addWidget(self.coord_label)
        
        self.device_touch_label = QLabel("设备触摸: --")
        self.device_touch_label.setStyleSheet("color: #00BFFF; font-size: 12px;")
        coord_layout.addWidget(self.device_touch_label)
        coord_layout.addStretch()
        left_panel.addLayout(coord_layout)
        
        # 快捷按钮
        btn_layout = QHBoxLayout()
        
        self.record_btn = QPushButton("⏺ 录制")
        self.record_btn.clicked.connect(self._toggle_recording)
        btn_layout.addWidget(self.record_btn)
        
        self.touch_monitor_btn = QPushButton("👆 监听触摸")
        self.touch_monitor_btn.clicked.connect(self._toggle_touch_monitor)
        btn_layout.addWidget(self.touch_monitor_btn)
        
        home_btn = QPushButton("🏠 Home")
        home_btn.clicked.connect(self._press_home)
        btn_layout.addWidget(home_btn)
        
        screenshot_btn = QPushButton("📷 截图")
        screenshot_btn.clicked.connect(self._save_screenshot)
        btn_layout.addWidget(screenshot_btn)
        
        left_panel.addLayout(btn_layout)
        main_layout.addLayout(left_panel, 3)
        
        # === 右侧：脚本和日志 ===
        right_panel = QVBoxLayout()
        
        # 标签页
        self.tabs = QTabWidget()
        
        # 脚本标签页
        script_tab = QWidget()
        script_layout = QVBoxLayout(script_tab)
        
        self.script_edit = QTextEdit()
        self.script_edit.setPlaceholderText("录制的脚本将显示在这里...\n\n快捷键:\n- 左键点击: 点击\n- 左键拖动: 滑动\n- 右键: 取消")
        self.script_edit.setStyleSheet("font-family: monospace; font-size: 12px;")
        script_layout.addWidget(self.script_edit)
        
        script_btn_layout = QHBoxLayout()
        
        play_btn = QPushButton("▶ 执行脚本")
        play_btn.clicked.connect(self._execute_script)
        script_btn_layout.addWidget(play_btn)
        
        clear_btn = QPushButton("🗑 清空")
        clear_btn.clicked.connect(self._clear_script)
        script_btn_layout.addWidget(clear_btn)
        
        save_btn = QPushButton("💾 保存")
        save_btn.clicked.connect(self._save_script)
        script_btn_layout.addWidget(save_btn)
        
        load_btn = QPushButton("📂 加载")
        load_btn.clicked.connect(self._load_script)
        script_btn_layout.addWidget(load_btn)
        
        script_layout.addLayout(script_btn_layout)
        self.tabs.addTab(script_tab, "📝 脚本")
        
        # 日志标签页
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("font-family: monospace; font-size: 11px; background-color: #1e1e2e;")
        log_layout.addWidget(self.log_text)
        
        log_btn_layout = QHBoxLayout()
        clear_log_btn = QPushButton("清空日志")
        clear_log_btn.clicked.connect(self._clear_logs)
        log_btn_layout.addWidget(clear_log_btn)
        log_btn_layout.addStretch()
        log_layout.addLayout(log_btn_layout)
        
        self.tabs.addTab(log_tab, "📋 操作日志")
        
        # === API 测试标签页 (增强版) ===
        api_tab = QWidget()
        api_main_layout = QVBoxLayout(api_tab)
        
        # 使用滚动区域
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        api_layout = QVBoxLayout(scroll_content)
        
        # ========== 1. 设备函数 ==========
        device_group = QGroupBox("📱 设备函数")
        device_layout = QVBoxLayout(device_group)
        
        row1 = QHBoxLayout()
        btn = QPushButton("设备信息")
        btn.clicked.connect(self._test_device_info)
        row1.addWidget(btn)
        
        btn = QPushButton("屏幕尺寸")
        btn.clicked.connect(self._test_screen_size)
        row1.addWidget(btn)
        
        btn = QPushButton("电池信息")
        btn.clicked.connect(self._test_battery)
        row1.addWidget(btn)
        
        btn = QPushButton("当前应用")
        btn.clicked.connect(self._test_app_info)
        row1.addWidget(btn)
        
        btn = QPushButton("屏幕锁定状态")
        btn.clicked.connect(self._test_lock_status)
        row1.addWidget(btn)
        
        device_layout.addLayout(row1)
        api_layout.addWidget(device_group)
        
        # ========== 2. 点击/操作函数 ==========
        action_group = QGroupBox("👆 点击/操作函数")
        action_layout = QVBoxLayout(action_group)
        
        # 坐标输入行
        coord_row = QHBoxLayout()
        coord_row.addWidget(QLabel("X:"))
        self.api_x_input = QSpinBox()
        self.api_x_input.setRange(0, 9999)
        self.api_x_input.setValue(100)
        coord_row.addWidget(self.api_x_input)
        
        coord_row.addWidget(QLabel("Y:"))
        self.api_y_input = QSpinBox()
        self.api_y_input.setRange(0, 9999)
        self.api_y_input.setValue(100)
        coord_row.addWidget(self.api_y_input)
        
        pick_btn = QPushButton("🎯 从屏幕取点")
        pick_btn.setToolTip("点击后在屏幕上点击获取坐标")
        pick_btn.clicked.connect(self._pick_coordinate)
        coord_row.addWidget(pick_btn)
        coord_row.addStretch()
        action_layout.addLayout(coord_row)
        
        # 操作按钮行
        action_btn_row = QHBoxLayout()
        btn = QPushButton("点击")
        btn.clicked.connect(self._test_click)
        action_btn_row.addWidget(btn)
        
        btn = QPushButton("双击")
        btn.clicked.connect(self._test_double_click)
        action_btn_row.addWidget(btn)
        
        btn = QPushButton("长按")
        btn.clicked.connect(self._test_long_click)
        action_btn_row.addWidget(btn)
        
        btn = QPushButton("输入文本")
        btn.clicked.connect(self._test_input_text)
        action_btn_row.addWidget(btn)
        
        action_layout.addLayout(action_btn_row)
        api_layout.addWidget(action_group)
        
        # ========== 3. 图色函数 ==========
        image_group = QGroupBox("🎨 图色函数")
        image_layout = QVBoxLayout(image_group)
        
        # 颜色输入行
        color_row = QHBoxLayout()
        color_row.addWidget(QLabel("颜色:"))
        self.api_color_input = QLineEdit()
        self.api_color_input.setPlaceholderText("#FFFFFF")
        self.api_color_input.setText("#FFFFFF")
        self.api_color_input.setMaximumWidth(100)
        color_row.addWidget(self.api_color_input)
        
        color_row.addWidget(QLabel("容差:"))
        self.api_tolerance_input = QSpinBox()
        self.api_tolerance_input.setRange(0, 255)
        self.api_tolerance_input.setValue(10)
        color_row.addWidget(self.api_tolerance_input)
        
        pick_color_btn = QPushButton("🎨 从屏幕取色")
        pick_color_btn.clicked.connect(self._pick_color)
        color_row.addWidget(pick_color_btn)
        color_row.addStretch()
        image_layout.addLayout(color_row)
        
        # 图色按钮行
        image_btn_row = QHBoxLayout()
        btn = QPushButton("截图")
        btn.clicked.connect(self._test_screenshot)
        image_btn_row.addWidget(btn)
        
        btn = QPushButton("取该点颜色")
        btn.clicked.connect(self._test_get_pixel)
        image_btn_row.addWidget(btn)
        
        btn = QPushButton("找色")
        btn.clicked.connect(self._test_find_color)
        image_btn_row.addWidget(btn)
        
        btn = QPushButton("比色")
        btn.clicked.connect(self._test_cmp_color)
        image_btn_row.addWidget(btn)
        
        image_layout.addLayout(image_btn_row)
        api_layout.addWidget(image_group)
        
        # ========== 4. 找图功能 ==========
        find_img_group = QGroupBox("🔍 找图功能")
        find_img_layout = QVBoxLayout(find_img_group)
        
        # 模板操作行
        template_row = QHBoxLayout()
        btn = QPushButton("📷 截取模板区域")
        btn.setToolTip("截取当前屏幕的一部分作为查找模板")
        btn.clicked.connect(self._capture_template)
        template_row.addWidget(btn)
        
        self.template_label = QLabel("无模板")
        self.template_label.setStyleSheet("color: #888;")
        template_row.addWidget(self.template_label)
        
        btn = QPushButton("找图")
        btn.clicked.connect(self._test_find_image)
        template_row.addWidget(btn)
        
        template_row.addStretch()
        find_img_layout.addLayout(template_row)
        api_layout.addWidget(find_img_group)
        
        # ========== 5. OCR 识别 ==========
        ocr_group = QGroupBox("📖 OCR识别 (需要WDA支持)")
        ocr_layout = QVBoxLayout(ocr_group)
        
        ocr_input_row = QHBoxLayout()
        ocr_input_row.addWidget(QLabel("查找文字:"))
        self.api_text_input = QLineEdit()
        self.api_text_input.setPlaceholderText("要查找的文字")
        self.api_text_input.setText("设置")
        ocr_input_row.addWidget(self.api_text_input)
        ocr_layout.addLayout(ocr_input_row)
        
        ocr_btn_row = QHBoxLayout()
        btn = QPushButton("OCR全屏识别")
        btn.clicked.connect(self._test_ocr)
        ocr_btn_row.addWidget(btn)
        
        btn = QPushButton("查找文字位置")
        btn.clicked.connect(self._test_find_text)
        ocr_btn_row.addWidget(btn)
        
        btn = QPushButton("扫描二维码")
        btn.clicked.connect(self._test_qrcode)
        ocr_btn_row.addWidget(btn)
        
        ocr_layout.addLayout(ocr_btn_row)
        api_layout.addWidget(ocr_group)
        
        # ========== 6. 应用操作 ==========
        app_group = QGroupBox("📲 应用操作")
        app_layout = QVBoxLayout(app_group)
        
        app_input_row = QHBoxLayout()
        app_input_row.addWidget(QLabel("Bundle ID:"))
        self.api_bundle_input = QLineEdit()
        self.api_bundle_input.setPlaceholderText("com.apple.Preferences")
        self.api_bundle_input.setText("com.apple.Preferences")
        app_input_row.addWidget(self.api_bundle_input)
        app_layout.addLayout(app_input_row)
        
        app_btn_row = QHBoxLayout()
        btn = QPushButton("启动应用")
        btn.clicked.connect(self._test_launch_app)
        app_btn_row.addWidget(btn)
        
        btn = QPushButton("关闭应用")
        btn.clicked.connect(self._test_terminate_app)
        app_btn_row.addWidget(btn)
        
        btn = QPushButton("返回桌面")
        btn.clicked.connect(self._press_home)
        app_btn_row.addWidget(btn)
        
        app_layout.addLayout(app_btn_row)
        api_layout.addWidget(app_group)
        
        # ========== 7. 工具函数 ==========
        utils_group = QGroupBox("🔧 工具函数")
        utils_layout = QHBoxLayout(utils_group)
        
        btn = QPushButton("剪贴板")
        btn.clicked.connect(self._test_clipboard)
        utils_layout.addWidget(btn)
        
        btn = QPushButton("震动")
        btn.clicked.connect(self._test_vibrate)
        utils_layout.addWidget(btn)
        
        btn = QPushButton("随机数")
        btn.clicked.connect(self._test_random)
        utils_layout.addWidget(btn)
        
        btn = QPushButton("MD5")
        btn.clicked.connect(self._test_md5)
        utils_layout.addWidget(btn)
        
        api_layout.addWidget(utils_group)
        
        # 添加弹性空间
        api_layout.addStretch()
        
        scroll_content.setLayout(api_layout)
        scroll.setWidget(scroll_content)
        api_main_layout.addWidget(scroll)
        
        # 结果显示区域
        result_group = QGroupBox("📋 测试结果")
        result_layout = QVBoxLayout(result_group)
        self.api_result_text = QTextEdit()
        self.api_result_text.setReadOnly(True)
        self.api_result_text.setPlaceholderText("点击上方按钮测试 API，结果将显示在这里...")
        self.api_result_text.setStyleSheet("font-family: monospace; font-size: 11px;")
        self.api_result_text.setMaximumHeight(200)
        result_layout.addWidget(self.api_result_text)
        result_group.setLayout(result_layout)
        api_main_layout.addWidget(result_group)
        
        self.tabs.addTab(api_tab, "🧪 API测试")
        
        right_panel.addWidget(self.tabs)
        main_layout.addLayout(right_panel, 2)
    
    def _setup_timers(self):
        # 触摸事件轮询定时器
        self.touch_poll_timer = QTimer()
        self.touch_poll_timer.timeout.connect(self._poll_touch_events)
        
        # 日志刷新定时器
        self.log_refresh_timer = QTimer()
        self.log_refresh_timer.timeout.connect(self._refresh_log_display)
        self.log_refresh_timer.start(500)
    
    def _add_log(self, op_type: str, details: str, source: str = "control"):
        log = OperationLog(op_type, details, source)
        self.operation_logs.append(log)
        if len(self.operation_logs) > self.max_logs:
            self.operation_logs = self.operation_logs[-self.max_logs:]
    
    def _refresh_log_display(self):
        if self.tabs.currentIndex() == 1:  # 日志标签页
            text = "\n".join(log.to_string() for log in self.operation_logs[-100:])
            self.log_text.setPlainText(text)
            self.log_text.verticalScrollBar().setValue(
                self.log_text.verticalScrollBar().maximum()
            )
    
    def _check_usb_on_start(self):
        """启动时检测 USB 设备"""
        self.usb_device = check_usb_device()
        if self.usb_device:
            self.usb_status_label.setText(
                f"🔌 USB: {self.usb_device['name']} ({self.usb_device['model']})"
            )
            self.usb_status_label.setStyleSheet("color: #4CAF50;")
            # 自动设置为 localhost
            if self.usb_auto_cb.isChecked():
                self.url_input.setText("http://localhost:8100")
        else:
            self.usb_status_label.setText("🔌 USB: 未检测到设备")
            self.usb_status_label.setStyleSheet("color: #888;")
    
    def _on_fps_change(self, value: int):
        self.fps_target_label.setText(str(value))
        if self.stream_thread:
            self.stream_thread.set_interval(1.0 / value)
    
    def _toggle_connection(self):
        if self.is_connected:
            self._disconnect()
        else:
            self._connect()
    
    def _connect(self):
        # 检查是否使用 USB
        if self.usb_auto_cb.isChecked():
            self.usb_device = check_usb_device()
            if self.usb_device:
                self.status_label.setText("正在启动 USB 转发...")
                self.connect_btn.setEnabled(False)
                QApplication.processEvents()
                
                if self.usb_relay.start(self.usb_device.get("udid")):
                    self.wda_url = "http://localhost:8100"
                    self.using_usb = True
                    self._add_log("USB", f"已启动 USB 转发 ({self.usb_device['name']})")
                else:
                    self.status_label.setText("USB 转发失败，尝试 WiFi...")
                    self.using_usb = False
        
        if not self.using_usb:
            self.wda_url = self.url_input.text().strip().rstrip('/')
        
        if not self.wda_url:
            QMessageBox.warning(self, "错误", "请输入 WDA 地址")
            self.connect_btn.setEnabled(True)
            return
        
        self.status_label.setText("正在连接...")
        self.connect_btn.setEnabled(False)
        QApplication.processEvents()
        
        try:
            resp = requests.post(f"{self.wda_url}/session",
                               json={"capabilities": {}}, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                self.session_id = data.get("sessionId") or data.get("value", {}).get("sessionId")
            
            if not self.session_id:
                raise Exception("无法获取 session ID")
            
        except Exception as e:
            self.status_label.setText(f"连接失败: {e}")
            self.status_label.setStyleSheet("color: #f44336;")
            self.connect_btn.setEnabled(True)
            if self.using_usb:
                self.usb_relay.stop()
                self.using_usb = False
            return
        
        # 启动截图线程
        target_fps = self.fps_slider.value()
        self.stream_thread = ScreenshotThread(self.wda_url)
        self.stream_thread.set_interval(1.0 / target_fps)
        self.stream_thread.frame_ready.connect(self._on_frame)
        self.stream_thread.fps_signal.connect(self._on_fps)
        self.stream_thread.latency_signal.connect(self._on_latency)
        self.stream_thread.start()
        
        self.is_connected = True
        conn_type = "USB" if self.using_usb else "WiFi"
        self.status_label.setText(f"已连接 ({conn_type})")
        self.status_label.setStyleSheet("color: #4CAF50;")
        self.connect_btn.setText("⏏ 断开")
        self.connect_btn.setEnabled(True)
        
        # 获取屏幕尺寸并计算缩放因子
        try:
            resp = requests.get(f"{self.wda_url}/session/{self.session_id}/window/size", timeout=5)
            if resp.status_code == 200:
                data = resp.json().get("value", {})
                self.wda_width = data.get("width", 375)
                self.wda_height = data.get("height", 667)
                print(f"[INFO] WDA 窗口尺寸: {self.wda_width}x{self.wda_height}")
        except:
            pass
        
        self._add_log("连接", f"已连接到 {self.wda_url} ({conn_type})")
    
    def _disconnect(self):
        if self.stream_thread:
            self.stream_thread.stop()
            self.stream_thread.wait(2000)
            self.stream_thread = None
        
        if self.is_touch_monitoring:
            self._toggle_touch_monitor()
        
        # 停止 USB 转发
        if self.using_usb:
            self.usb_relay.stop()
            self.using_usb = False
        
        self.session_id = None
        self.is_connected = False
        self.status_label.setText("已断开")
        self.status_label.setStyleSheet("color: #888;")
        self.fps_label.setText("FPS: --")
        self.latency_label.setText("延迟: --")
        self.connect_btn.setText("🔗 连接")
        
        self._add_log("断开", "已断开连接")
    
    def _on_frame(self, qimg: QImage, dev_w: int, dev_h: int):
        # 更新屏幕缩放因子
        if self.wda_width > 0:
            self.screen_scale = dev_w / self.wda_width
        self.screen_canvas.set_image(qimg, dev_w, dev_h)
    
    def _on_fps(self, fps: float):
        self.fps_label.setText(f"FPS: {fps:.1f}")
    
    def _on_latency(self, ms: int):
        # 根据延迟设置颜色
        if ms < 200:
            color = "#4CAF50"  # 绿色 - 流畅
        elif ms < 400:
            color = "#FF9800"  # 橙色 - 一般
        else:
            color = "#f44336"  # 红色 - 慢
        self.latency_label.setText(f"延迟: {ms}ms")
        self.latency_label.setStyleSheet(f"color: {color}; font-weight: bold;")
    
    def _on_coord(self, x: int, y: int):
        self.coord_label.setText(f"坐标: ({x}, {y})")
    
    def _on_click(self, x: int, y: int):
        # 检查是否在取点/取色模式
        if self.pick_mode:
            self._on_screen_click_for_api(x, y)
            return
        
        if not self.session_id:
            return
        
        # 转换为 WDA 点坐标
        wda_x = int(x / self.screen_scale)
        wda_y = int(y / self.screen_scale)
        
        self._add_log("点击", f"({x},{y}) -> WDA({wda_x},{wda_y})")
        
        if self.is_recording:
            self.recorded_actions.append({
                "type": "click",
                "x": wda_x,
                "y": wda_y
            })
            self._update_script_display()
        
        threading.Thread(target=self._do_click, args=(wda_x, wda_y), daemon=True).start()
    
    def _do_click(self, x: int, y: int):
        try:
            actions = {
                "actions": [
                    {
                        "type": "pointer",
                        "id": "finger1",
                        "parameters": {"pointerType": "touch"},
                        "actions": [
                            {"type": "pointerMove", "duration": 0, "x": x, "y": y},
                            {"type": "pointerDown", "button": 0},
                            {"type": "pause", "duration": 50},
                            {"type": "pointerUp", "button": 0}
                        ]
                    }
                ]
            }
            requests.post(
                f"{self.wda_url}/session/{self.session_id}/actions",
                json=actions,
                timeout=5
            )
        except Exception as e:
            print(f"[ERROR] 点击失败: {e}")
    
    def _on_drag(self, from_x: int, from_y: int, to_x: int, to_y: int):
        if not self.session_id:
            return
        
        # 转换为 WDA 点坐标
        wda_from_x = int(from_x / self.screen_scale)
        wda_from_y = int(from_y / self.screen_scale)
        wda_to_x = int(to_x / self.screen_scale)
        wda_to_y = int(to_y / self.screen_scale)
        
        self._add_log("滑动", f"({wda_from_x},{wda_from_y}) -> ({wda_to_x},{wda_to_y})")
        
        if self.is_recording:
            self.recorded_actions.append({
                "type": "swipe",
                "from_x": wda_from_x,
                "from_y": wda_from_y,
                "to_x": wda_to_x,
                "to_y": wda_to_y
            })
            self._update_script_display()
        
        threading.Thread(target=self._do_drag,
                        args=(wda_from_x, wda_from_y, wda_to_x, wda_to_y), daemon=True).start()
    
    def _do_drag(self, from_x: int, from_y: int, to_x: int, to_y: int):
        try:
            actions = {
                "actions": [
                    {
                        "type": "pointer",
                        "id": "finger1",
                        "parameters": {"pointerType": "touch"},
                        "actions": [
                            {"type": "pointerMove", "duration": 0, "x": from_x, "y": from_y},
                            {"type": "pointerDown", "button": 0},
                            {"type": "pause", "duration": 10},
                            {"type": "pointerMove", "duration": 250, "x": to_x, "y": to_y},
                            {"type": "pointerUp", "button": 0}
                        ]
                    }
                ]
            }
            requests.post(
                f"{self.wda_url}/session/{self.session_id}/actions",
                json=actions,
                timeout=10
            )
        except Exception as e:
            print(f"[ERROR] 滑动失败: {e}")
    
    def _on_right_click(self, x: int, y: int):
        self._add_log("右键", f"({x}, {y}) - 已取消")
    
    def _toggle_recording(self):
        if self.is_recording:
            self.is_recording = False
            self.record_btn.setText("⏺ 录制")
            self.record_btn.setStyleSheet("")
            self._add_log("录制", "停止录制")
        else:
            self.is_recording = True
            self.record_btn.setText("⏹ 停止")
            self.record_btn.setStyleSheet("background-color: #f44336;")
            self._add_log("录制", "开始录制")
    
    def _update_script_display(self):
        lines = []
        for action in self.recorded_actions:
            if action["type"] == "click":
                lines.append(f"click({action['x']}, {action['y']})")
            elif action["type"] == "swipe":
                lines.append(f"swipe({action['from_x']}, {action['from_y']}, {action['to_x']}, {action['to_y']})")
            elif action["type"] == "delay":
                lines.append(f"delay({action['ms']})")
        
        self.script_edit.setPlainText("\n".join(lines))
    
    def _toggle_touch_monitor(self):
        if not self.wda_url:
            return
        
        if self.is_touch_monitoring:
            threading.Thread(target=lambda: requests.post(
                f"{self.wda_url}/wda/touch/stop", timeout=5
            ), daemon=True).start()
            self.touch_poll_timer.stop()
            self.is_touch_monitoring = False
            self.touch_monitor_btn.setText("👆 监听触摸")
            self.device_touch_label.setText("设备触摸: 已停止")
            self._add_log("监听", "停止设备触摸监听")
        else:
            try:
                resp = requests.post(f"{self.wda_url}/wda/touch/start", timeout=5)
                if resp.status_code == 200:
                    data = resp.json().get("value", {})
                    if data.get("success"):
                        self.touch_poll_timer.start(50)
                        self.is_touch_monitoring = True
                        self.touch_monitor_btn.setText("⏹ 停止监听")
                        self.device_touch_label.setText("设备触摸: 监听中...")
                        self._add_log("监听", "开始设备触摸监听")
                    else:
                        msg = data.get("message", "启动失败")
                        self.device_touch_label.setText(f"设备触摸: {msg}")
                        self._add_log("监听", f"启动失败: {msg}")
            except Exception as e:
                self.device_touch_label.setText(f"设备触摸: 错误")
                self._add_log("监听", f"错误: {str(e)}")
    
    def _poll_touch_events(self):
        if not self.wda_url:
            return
        
        try:
            resp = requests.get(f"{self.wda_url}/wda/touch/events", timeout=1)
            if resp.status_code == 200:
                data = resp.json().get("value", {})
                events = data.get("events", [])
                for event in events:
                    x = int(event.get("x", 0))
                    y = int(event.get("y", 0))
                    event_type = event.get("type", "?")
                    
                    self.device_touch_label.setText(f"设备触摸: {event_type} ({x}, {y})")
                    self.device_touch_label.setStyleSheet("color: #00FF00; font-size: 12px;")
                    
                    # 在画布上显示
                    self.screen_canvas.add_device_touch(x, y, event_type)
                    
                    # 添加日志
                    self._add_log(f"设备{event_type}", f"({x}, {y})", source="device")
        except:
            pass
    
    def _press_home(self):
        if not self.wda_url:
            return
        self._add_log("Home", "按下 Home 键")
        threading.Thread(target=lambda: requests.post(
            f"{self.wda_url}/wda/homescreen", timeout=5
        ), daemon=True).start()
    
    def _save_screenshot(self):
        if self.screen_canvas.pixmap():
            path = f"screenshot_{int(time.time())}.png"
            self.screen_canvas.pixmap().save(path)
            self.status_label.setText(f"已保存: {path}")
            self._add_log("截图", f"保存到 {path}")
    
    def _execute_script(self):
        if not self.session_id:
            QMessageBox.warning(self, "错误", "请先连接设备")
            return
        
        script_text = self.script_edit.toPlainText().strip()
        if not script_text:
            return
        
        self._add_log("执行", "开始执行脚本")
        threading.Thread(target=self._run_script, args=(script_text,), daemon=True).start()
    
    def _run_script(self, script_text: str):
        lines = script_text.strip().split("\n")
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            
            try:
                if line.startswith("click("):
                    parts = line[6:-1].split(",")
                    x, y = int(parts[0].strip()), int(parts[1].strip())
                    self._do_click(x, y)
                    time.sleep(0.3)
                elif line.startswith("swipe("):
                    parts = line[6:-1].split(",")
                    from_x, from_y = int(parts[0].strip()), int(parts[1].strip())
                    to_x, to_y = int(parts[2].strip()), int(parts[3].strip())
                    self._do_drag(from_x, from_y, to_x, to_y)
                    time.sleep(0.5)
                elif line.startswith("delay("):
                    ms = int(line[6:-1].strip())
                    time.sleep(ms / 1000)
            except Exception as e:
                print(f"脚本执行错误: {line} - {e}")
    
    def _clear_script(self):
        self.script_edit.clear()
        self.recorded_actions = []
    
    def _save_script(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存脚本", "", "脚本文件 (*.txt)")
        if path:
            with open(path, "w") as f:
                f.write(self.script_edit.toPlainText())
            self._add_log("保存", f"脚本保存到 {path}")
    
    def _load_script(self):
        path, _ = QFileDialog.getOpenFileName(self, "加载脚本", "", "脚本文件 (*.txt)")
        if path:
            with open(path, "r") as f:
                self.script_edit.setPlainText(f.read())
            self._add_log("加载", f"从 {path} 加载脚本")
    
    def _clear_logs(self):
        self.operation_logs = []
        self.log_text.clear()
    
    def closeEvent(self, event):
        if self.is_touch_monitoring:
            self.touch_poll_timer.stop()
            try:
                requests.post(f"{self.wda_url}/wda/touch/stop", timeout=2)
            except:
                pass
        self._disconnect()
        event.accept()
    
    # ========== API 测试方法 ==========
    
    def _show_api_result(self, title: str, result):
        """显示 API 测试结果"""
        text = f"=== {title} ===\n"
        if isinstance(result, dict):
            text += json.dumps(result, indent=2, ensure_ascii=False)
        elif isinstance(result, list):
            text += json.dumps(result, indent=2, ensure_ascii=False)
        else:
            text += str(result)
        text += f"\n\n[{datetime.now().strftime('%H:%M:%S')}]"
        self.api_result_text.setText(text)
        self._add_log("API测试", title)
    
    def _test_device_info(self):
        """测试设备信息"""
        if not self.wda_url:
            return
        try:
            resp = requests.get(f"{self.wda_url}/status", timeout=5)
            data = resp.json().get("value", {})
            info = {
                "名称": data.get("name", "未知"),
                "iOS版本": data.get("os", {}).get("version", "未知"),
                "设备型号": data.get("model", "未知"),
                "UUID": data.get("uuid", "未知"),
                "SDK版本": data.get("sdkVersion", "未知"),
            }
            self._show_api_result("设备信息", info)
        except Exception as e:
            self._show_api_result("设备信息", f"错误: {e}")
    
    def _test_screen_size(self):
        """测试屏幕尺寸"""
        if not self.session_id:
            return
        try:
            resp = requests.get(f"{self.wda_url}/session/{self.session_id}/window/size", timeout=5)
            data = resp.json().get("value", {})
            data["scale"] = self.screen_scale
            data["screenshot_size"] = f"{int(data.get('width', 0) * self.screen_scale)}x{int(data.get('height', 0) * self.screen_scale)}"
            self._show_api_result("屏幕尺寸", data)
        except Exception as e:
            self._show_api_result("屏幕尺寸", f"错误: {e}")
    
    def _test_battery(self):
        """测试电池信息"""
        if not self.session_id:
            return
        try:
            resp = requests.get(f"{self.wda_url}/session/{self.session_id}/wda/batteryInfo", timeout=5)
            data = resp.json().get("value", {})
            self._show_api_result("电池信息", data)
        except Exception as e:
            self._show_api_result("电池信息", f"错误: {e}")
    
    def _test_app_info(self):
        """测试应用信息"""
        if not self.session_id:
            return
        try:
            resp = requests.get(f"{self.wda_url}/session/{self.session_id}/wda/activeAppInfo", timeout=5)
            data = resp.json().get("value", {})
            self._show_api_result("当前应用", data)
        except Exception as e:
            self._show_api_result("当前应用", f"错误: {e}")
    
    def _test_screenshot(self):
        """测试截图"""
        if not self.wda_url:
            return
        try:
            start = time.time()
            resp = requests.get(f"{self.wda_url}/screenshot", timeout=5)
            elapsed = time.time() - start
            data = resp.json()
            img_data = data.get("value", "")
            result = {
                "耗时": f"{elapsed*1000:.0f}ms",
                "图片大小": f"{len(img_data) // 1024}KB (base64)",
                "状态": "成功" if img_data else "失败"
            }
            self._show_api_result("截图", result)
        except Exception as e:
            self._show_api_result("截图", f"错误: {e}")
    
    def _test_get_pixel(self):
        """测试获取像素颜色"""
        try:
            resp = requests.get(f"{self.wda_url}/wda/pixel?x=100&y=100", timeout=5)
            data = resp.json().get("value", {})
            self._show_api_result("像素颜色 (100,100)", data)
        except Exception as e:
            self._show_api_result("像素颜色", f"错误: {e}")
    
    def _test_find_color(self):
        """测试找色"""
        try:
            resp = requests.post(
                f"{self.wda_url}/wda/findColor",
                json={"color": "#FFFFFF", "tolerance": 10},
                timeout=10
            )
            data = resp.json().get("value", {})
            self._show_api_result("找色 #FFFFFF", data)
        except Exception as e:
            self._show_api_result("找色", f"错误: {e}")
    
    def _test_multi_color(self):
        """测试多点找色"""
        try:
            resp = requests.post(
                f"{self.wda_url}/wda/findMultiColor",
                json={
                    "firstColor": "#FFFFFF",
                    "offsetColors": [{"offset": [10, 0], "color": "#000000"}],
                    "tolerance": 15
                },
                timeout=10
            )
            data = resp.json().get("value", {})
            self._show_api_result("多点找色", data)
        except Exception as e:
            self._show_api_result("多点找色", f"错误: {e}")
    
    def _test_ocr(self):
        """测试 OCR"""
        try:
            resp = requests.post(f"{self.wda_url}/wda/ocr", json={}, timeout=15)
            data = resp.json().get("value", {})
            self._show_api_result("OCR识别", data)
        except Exception as e:
            self._show_api_result("OCR识别", f"错误: {e}")
    
    def _test_find_text(self):
        """测试查找文字"""
        text = self.api_text_input.text().strip()
        if not text:
            self._show_api_result("查找文字", "请输入要查找的文字")
            return
            
        try:
            resp = requests.post(
                f"{self.wda_url}/wda/findText",
                json={"text": text},
                timeout=15,
            )
            data = resp.json().get("value", {})
            self._show_api_result(f"查找文字 '{text}'", data)
        except Exception as e:
            self._show_api_result("查找文字", f"错误: {e}")
    
    def _test_qrcode(self):
        """测试二维码扫描"""
        try:
            resp = requests.post(f"{self.wda_url}/wda/scanQrcode", json={}, timeout=10)
            data = resp.json().get("value", {})
            self._show_api_result("二维码扫描", data)
        except Exception as e:
            self._show_api_result("二维码扫描", f"错误: {e}")
    
    def _test_sandbox(self):
        """测试沙盒路径"""
        try:
            resp = requests.get(f"{self.wda_url}/wda/sandbox", timeout=5)
            data = resp.json().get("value", {})
            self._show_api_result("沙盒路径", data)
        except Exception as e:
            self._show_api_result("沙盒路径", f"错误: {e}")
    
    def _test_clipboard(self):
        """测试剪贴板"""
        if not self.session_id:
            return
        try:
            resp = requests.post(
                f"{self.wda_url}/session/{self.session_id}/wda/getPasteboard",
                json={},
                timeout=5
            )
            data = resp.json().get("value", "")
            self._show_api_result("剪贴板内容", {"content": data})
        except Exception as e:
            self._show_api_result("剪贴板", f"错误: {e}")
    
    def _test_list_files(self):
        """测试列出文件"""
        try:
            resp = requests.get(f"{self.wda_url}/wda/files?path=/", timeout=5)
            data = resp.json().get("value", {})
            self._show_api_result("文件列表", data)
        except Exception as e:
            self._show_api_result("文件列表", f"错误: {e}")
    
    def _test_vibrate(self):
        """测试震动"""
        try:
            resp = requests.post(f"{self.wda_url}/wda/vibrate", json={}, timeout=5)
            result = "成功" if resp.status_code == 200 else "失败"
            self._show_api_result("震动", {"结果": result})
        except Exception as e:
            self._show_api_result("震动", f"错误: {e}")
    
    def _test_random(self):
        """测试随机数"""
        import random
        nums = [random.randint(1, 100) for _ in range(10)]
        self._show_api_result("随机数 (本地)", {"numbers": nums})
    
    def _test_md5(self):
        """测试 MD5"""
        import hashlib
        text = "Hello ECWDA"
        md5 = hashlib.md5(text.encode()).hexdigest()
        self._show_api_result("MD5 (本地)", {"input": text, "md5": md5})
    
    def _test_base64(self):
        """测试 Base64"""
        text = "Hello ECWDA"
        encoded = base64.b64encode(text.encode()).decode()
        decoded = base64.b64decode(encoded).decode()
        self._show_api_result("Base64 (本地)", {
            "input": text,
            "encoded": encoded,
            "decoded": decoded
        })
    
    def _test_yolo_info(self):
        """测试 YOLO 模型信息"""
        try:
            resp = requests.get(f"{self.wda_url}/wda/yolo/info", timeout=5)
            data = resp.json().get("value", {})
            self._show_api_result("YOLO 模型信息", data)
        except Exception as e:
            self._show_api_result("YOLO 模型信息", f"错误: {e}")
    
    def _test_yolo_detect(self):
        """测试 YOLO 检测"""
        try:
            resp = requests.post(
                f"{self.wda_url}/wda/yolo/detect",
                json={"confidence": 0.5, "maxResults": 10},
                timeout=15
            )
            data = resp.json().get("value", {})
            self._show_api_result("YOLO 目标检测", data)
        except Exception as e:
            self._show_api_result("YOLO 目标检测", f"错误: {e}")
    
    # ========== 新增 API 测试方法 ==========
    
    def _pick_coordinate(self):
        """从屏幕取点"""
        self.pick_mode = "coord"
        self.status_label.setText("🎯 请在屏幕上点击获取坐标...")
        self.status_label.setStyleSheet("color: #FFD700;")
        self._show_api_result("取点模式", "请在左侧屏幕上点击，坐标将自动填入")
    
    def _pick_color(self):
        """从屏幕取色"""
        self.pick_mode = "color"
        self.status_label.setText("🎨 请在屏幕上点击获取颜色...")
        self.status_label.setStyleSheet("color: #FFD700;")
        self._show_api_result("取色模式", "请在左侧屏幕上点击，颜色将自动填入")
    
    def _on_screen_click_for_api(self, x: int, y: int):
        """处理用于 API 测试的屏幕点击"""
        if self.pick_mode == "coord":
            # 转换为 WDA 点坐标
            wda_x = int(x / self.screen_scale)
            wda_y = int(y / self.screen_scale)
            self.api_x_input.setValue(wda_x)
            self.api_y_input.setValue(wda_y)
            self._show_api_result("坐标已获取", {"x": wda_x, "y": wda_y, "像素坐标": {"x": x, "y": y}})
            self.pick_mode = None
            self._restore_status()
        elif self.pick_mode == "color":
            # 获取颜色
            wda_x = int(x / self.screen_scale)
            wda_y = int(y / self.screen_scale)
            self._get_and_fill_color(wda_x, wda_y)
            self.pick_mode = None
            self._restore_status()
    
    def _restore_status(self):
        """恢复状态栏"""
        if self.is_connected:
            conn_type = "USB" if self.using_usb else "WiFi"
            self.status_label.setText(f"已连接 ({conn_type})")
            self.status_label.setStyleSheet("color: #4CAF50;")
        else:
            self.status_label.setText("未连接")
            self.status_label.setStyleSheet("color: #888;")
    
    def _get_and_fill_color(self, x: int, y: int):
        """获取颜色并填入输入框"""
        try:
            # 从当前帧获取颜色
            if self.screen_canvas._current_frame:
                frame = self.screen_canvas._current_frame
                px = int(x * self.screen_scale)
                py = int(y * self.screen_scale)
                if 0 <= px < frame.width() and 0 <= py < frame.height():
                    color = frame.pixelColor(px, py)
                    hex_color = f"#{color.red():02X}{color.green():02X}{color.blue():02X}"
                    self.api_color_input.setText(hex_color)
                    self._show_api_result("颜色已获取", {
                        "颜色": hex_color,
                        "RGB": f"({color.red()}, {color.green()}, {color.blue()})",
                        "坐标": {"x": x, "y": y}
                    })
                    return
            self._show_api_result("取色失败", "无法获取颜色")
        except Exception as e:
            self._show_api_result("取色失败", f"错误: {e}")
    
    def _test_click(self):
        """测试点击"""
        if not self.session_id:
            return
        x = self.api_x_input.value()
        y = self.api_y_input.value()
        try:
            actions = {
                "actions": [{
                    "type": "pointer", "id": "finger1",
                    "parameters": {"pointerType": "touch"},
                    "actions": [
                        {"type": "pointerMove", "duration": 0, "x": x, "y": y},
                        {"type": "pointerDown", "button": 0},
                        {"type": "pause", "duration": 50},
                        {"type": "pointerUp", "button": 0}
                    ]
                }]
            }
            resp = requests.post(
                f"{self.wda_url}/session/{self.session_id}/actions",
                json=actions, timeout=5
            )
            result = "成功" if resp.status_code == 200 else f"失败 ({resp.status_code})"
            self._show_api_result(f"点击 ({x}, {y})", {"结果": result})
        except Exception as e:
            self._show_api_result("点击", f"错误: {e}")
    
    def _test_double_click(self):
        """测试双击"""
        if not self.session_id:
            return
        x = self.api_x_input.value()
        y = self.api_y_input.value()
        try:
            resp = requests.post(
                f"{self.wda_url}/session/{self.session_id}/wda/doubleTap",
                json={"x": x, "y": y}, timeout=5
            )
            result = "成功" if resp.status_code == 200 else f"失败 ({resp.status_code})"
            self._show_api_result(f"双击 ({x}, {y})", {"结果": result})
        except Exception as e:
            self._show_api_result("双击", f"错误: {e}")
    
    def _test_long_click(self):
        """测试长按"""
        if not self.session_id:
            return
        x = self.api_x_input.value()
        y = self.api_y_input.value()
        try:
            resp = requests.post(
                f"{self.wda_url}/session/{self.session_id}/wda/touchAndHold",
                json={"x": x, "y": y, "duration": 1.0}, timeout=5
            )
            result = "成功" if resp.status_code == 200 else f"失败 ({resp.status_code})"
            self._show_api_result(f"长按 ({x}, {y})", {"结果": result})
        except Exception as e:
            self._show_api_result("长按", f"错误: {e}")
    
    def _test_input_text(self):
        """测试输入文本"""
        if not self.session_id:
            return
        text, ok = QInputDialog.getText(self, "输入文本", "请输入要发送的文本:")
        if ok and text:
            try:
                resp = requests.post(
                    f"{self.wda_url}/session/{self.session_id}/wda/keys",
                    json={"value": list(text)}, timeout=5
                )
                result = "成功" if resp.status_code == 200 else f"失败 ({resp.status_code})"
                self._show_api_result(f"输入文本", {"文本": text, "结果": result})
            except Exception as e:
                self._show_api_result("输入文本", f"错误: {e}")
    
    def _test_cmp_color(self):
        """测试比色"""
        x = self.api_x_input.value()
        y = self.api_y_input.value()
        target_color = self.api_color_input.text().strip()
        tolerance = self.api_tolerance_input.value()
        
        # 从当前帧获取颜色比较
        if self.screen_canvas._current_frame:
            frame = self.screen_canvas._current_frame
            px = int(x * self.screen_scale)
            py = int(y * self.screen_scale)
            if 0 <= px < frame.width() and 0 <= py < frame.height():
                color = frame.pixelColor(px, py)
                actual_hex = f"#{color.red():02X}{color.green():02X}{color.blue():02X}"
                
                # 比较颜色
                try:
                    target = target_color.lstrip('#')
                    tr, tg, tb = int(target[0:2], 16), int(target[2:4], 16), int(target[4:6], 16)
                    match = (abs(color.red() - tr) <= tolerance and
                            abs(color.green() - tg) <= tolerance and
                            abs(color.blue() - tb) <= tolerance)
                    self._show_api_result("比色结果", {
                        "坐标": f"({x}, {y})",
                        "目标颜色": target_color,
                        "实际颜色": actual_hex,
                        "容差": tolerance,
                        "匹配": "✅ 匹配" if match else "❌ 不匹配"
                    })
                except Exception as e:
                    self._show_api_result("比色", f"颜色解析错误: {e}")
        else:
            self._show_api_result("比色", "无法获取屏幕颜色")
    
    def _test_lock_status(self):
        """测试屏幕锁定状态"""
        if not self.session_id:
            return
        try:
            resp = requests.get(f"{self.wda_url}/session/{self.session_id}/wda/locked", timeout=5)
            data = resp.json().get("value", False)
            self._show_api_result("屏幕锁定状态", {"锁定": "是" if data else "否"})
        except Exception as e:
            self._show_api_result("屏幕锁定状态", f"错误: {e}")
    
    def _test_launch_app(self):
        """测试启动应用"""
        if not self.session_id:
            return
        bundle_id = self.api_bundle_input.text().strip()
        if not bundle_id:
            self._show_api_result("启动应用", "请输入 Bundle ID")
            return
        try:
            resp = requests.post(
                f"{self.wda_url}/session/{self.session_id}/wda/apps/launch",
                json={"bundleId": bundle_id}, timeout=10
            )
            result = "成功" if resp.status_code == 200 else f"失败 ({resp.status_code})"
            self._show_api_result(f"启动应用 {bundle_id}", {"结果": result})
        except Exception as e:
            self._show_api_result("启动应用", f"错误: {e}")
    
    def _test_terminate_app(self):
        """测试关闭应用"""
        if not self.session_id:
            return
        bundle_id = self.api_bundle_input.text().strip()
        if not bundle_id:
            self._show_api_result("关闭应用", "请输入 Bundle ID")
            return
        try:
            resp = requests.post(
                f"{self.wda_url}/session/{self.session_id}/wda/apps/terminate",
                json={"bundleId": bundle_id}, timeout=5
            )
            result = "成功" if resp.status_code == 200 else f"失败 ({resp.status_code})"
            self._show_api_result(f"关闭应用 {bundle_id}", {"结果": result})
        except Exception as e:
            self._show_api_result("关闭应用", f"错误: {e}")
    
    def _capture_template(self):
        """截取模板区域"""
        if not self.screen_canvas._current_frame:
            self._show_api_result("截取模板", "请先连接设备")
            return
        
        # 提示用户输入区域
        text, ok = QInputDialog.getText(
            self, "截取模板区域",
            "请输入截取区域 (x,y,w,h)，例如: 100,200,50,30"
        )
        if ok and text:
            try:
                parts = [int(p.strip()) for p in text.split(',')]
                if len(parts) != 4:
                    raise ValueError("需要4个数值")
                x, y, w, h = parts
                
                # 从当前帧截取
                frame = self.screen_canvas._current_frame
                # 转换为像素坐标
                px = int(x * self.screen_scale)
                py = int(y * self.screen_scale)
                pw = int(w * self.screen_scale)
                ph = int(h * self.screen_scale)
                
                cropped = frame.copy(px, py, pw, ph)
                
                # 转为 base64
                buffer = BytesIO()
                qba = cropped.bits()
                qba.setsize(cropped.byteCount())
                img = Image.frombytes("RGB", (cropped.width(), cropped.height()),
                                     bytes(qba), "raw", "RGB")
                img.save(buffer, format="PNG")
                self.template_image_data = base64.b64encode(buffer.getvalue()).decode()
                
                self.template_label.setText(f"模板: {w}x{h}")
                self.template_label.setStyleSheet("color: #4CAF50;")
                self._show_api_result("模板已截取", {
                    "区域": f"({x}, {y}, {w}, {h})",
                    "大小": f"{pw}x{ph} 像素"
                })
            except Exception as e:
                self._show_api_result("截取模板失败", f"错误: {e}")
    
    def _test_find_image(self):
        """测试找图 (客户端实现)"""
        if not self.template_image_data:
            self._show_api_result("找图", "请先截取模板图片")
            return
        
        if not self.screen_canvas._current_frame:
            self._show_api_result("找图", "请先连接设备")
            return
        
        self._show_api_result("找图", "找图功能需要 OpenCV，将在后续版本实现\n\n提示: 可以尝试使用 OCR 查找文字代替")


def main():
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    
    # 深色主题
    palette = QPalette()
    palette.setColor(QPalette.Window, QColor(30, 30, 46))
    palette.setColor(QPalette.WindowText, Qt.white)
    palette.setColor(QPalette.Base, QColor(25, 25, 40))
    palette.setColor(QPalette.Text, Qt.white)
    palette.setColor(QPalette.Button, QColor(45, 45, 65))
    palette.setColor(QPalette.ButtonText, Qt.white)
    palette.setColor(QPalette.Highlight, QColor(100, 100, 200))
    palette.setColor(QPalette.HighlightedText, Qt.white)
    app.setPalette(palette)
    
    window = ControlCenter()
    window.show()
    
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
