__version__ = "1.1.0"

import subprocess
import pygame
import cv2
from pyzbar.pyzbar import decode

from pibooth.utils import LOGGER
from pibooth.pictures import get_pygame_font

CUSTOM_STATE = "wifi_setup"
FAILED_STATE = "wifi_failed"
CONNECTED_STATE = "wifi_connected"
QR_SCAN_STATE = "wifi_qr_scan"


# ----------------------------------------------------------------------
# WiFi Manager (scan, connect, remember last network via pibooth.cfg)
# ----------------------------------------------------------------------
class WifiManager:

    def __init__(self, cfg):
        self.cfg = cfg

    @property
    def last_used(self):
        return self.cfg.get('WIFI', 'last_ssid')

    def save_last_used(self, ssid):
        self.cfg.set('WIFI', 'last_ssid', ssid)
        self.cfg.save()

    def scan(self):
        try:
            result = subprocess.check_output(
                ["nmcli", "-t", "-f", "SSID,SIGNAL", "dev", "wifi"]
            )
            networks = []
            for line in result.decode().splitlines():
                if ":" in line:
                    ssid, signal = line.split(":", 1)
                    if ssid.strip():
                        networks.append({
                            "ssid": ssid.strip(),
                            "signal": int(signal or 0)
                        })
            return networks
        except Exception:
            return []

    def connect(self, ssid, password):
        try:
            if password:
                subprocess.check_call(
                    ["nmcli", "dev", "wifi", "connect", ssid, "password", password]
                )
            else:
                subprocess.check_call(
                    ["nmcli", "dev", "wifi", "connect", ssid]
                )
            self.save_last_used(ssid)
            return True
        except subprocess.CalledProcessError:
            return False

    def auto_reconnect(self):
        ssid = self.last_used
        if not ssid:
            return False
        try:
            subprocess.check_call(
                ["nmcli", "dev", "wifi", "connect", ssid]
            )
            return True
        except Exception:
            return False


# ----------------------------------------------------------------------
# On-screen keyboard
# ----------------------------------------------------------------------
class OnScreenKeyboard:

    def __init__(self, screen, font):
        self.screen = screen
        self.font = font
        self.shift = False
        self.text = ""
        self.key_rects = []

        self.rows = [
            list("qwertyuiop"),
            list("asdfghjkl"),
            list("zxcvbnm"),
        ]

        self.specials = ["SHIFT", "SPACE", "BACK", "OK"]

    def draw(self):
        self.key_rects = []
        y = 300

        # Letter rows
        for row in self.rows:
            x = 60
            for char in row:
                label = char.upper() if self.shift else char
                rect = pygame.Rect(x, y, 80, 80)
                pygame.draw.rect(self.screen, (70, 70, 70), rect)
                txt = self.font.render(label, True, (255, 255, 255))
                self.screen.blit(txt, (x + 25, y + 20))
                self.key_rects.append((rect, label))
                x += 90
            y += 90

        # Special keys
        x_positions = [60, 200, 500, 700]
        for key, x in zip(self.specials, x_positions):
            rect = pygame.Rect(x, y, 150, 80)
            pygame.draw.rect(self.screen, (120, 120, 120), rect)
            txt = self.font.render(key, True, (255, 255, 255))
            self.screen.blit(txt, (x + 20, y + 20))
            self.key_rects.append((rect, key))

    def handle_event(self, event):
        if event.type != pygame.MOUSEBUTTONDOWN:
            return None

        pos = event.pos

        for rect, key in self.key_rects:
            if rect.collidepoint(pos):

                if key == "SHIFT":
                    self.shift = not self.shift

                elif key == "BACK":
                    self.text = self.text[:-1]

                elif key == "SPACE":
                    self.text += " "

                elif key == "OK":
                    return "OK"

                else:
                    self.text += key

        return None


# ----------------------------------------------------------------------
# Main plugin class (standard Pibooth hooks)
# ----------------------------------------------------------------------
class PiboothWifiSetupPlugin:

    def __init__(self, app):
        self.app = app
        self.wifi = WifiManager(app.config)
        self.networks = []
        self.selected = 0
        self.scroll_offset = 0
        self.entering_password = False
        self.keyboard = None
        self.done = False
        self.qr_cam = None

    # ---------------------------------------------------------
    # HOOK: Configure plugin options in pibooth.cfg
    # ---------------------------------------------------------
    def pibooth_configure(self, cfg):
        if not cfg.has_section('WIFI'):
            cfg.add_section('WIFI')
        if not cfg.has_option('WIFI', 'last_ssid'):
            cfg.set('WIFI', 'last_ssid', '')

    # ---------------------------------------------------------
    # HOOK: Called when Pibooth starts
    # ---------------------------------------------------------
    def pibooth_startup(self, app):
        if self.wifi.auto_reconnect():
            LOGGER.info("Auto-reconnected to last WiFi")
            self.done = True
            return

        self.networks = self.wifi.scan()

    # ---------------------------------------------------------
    # HOOK: Before entering WAIT state
    # ---------------------------------------------------------
    def pibooth_state_before_wait(self, app, state):
        if not self.done:
            return CUSTOM_STATE

    # ---------------------------------------------------------
    # HOOK: Main state handler
    # ---------------------------------------------------------
    def pibooth_state_do(self, app, state, events):
        screen = app.window.surface

        if state.name == CUSTOM_STATE:
            return self.do_wifi_setup(app, screen, events)

        if state.name == FAILED_STATE:
            return self.do_failed_screen(app, screen, events)

        if state.name == CONNECTED_STATE:
            return self.do_connected_screen(app, screen)

        if state.name == QR_SCAN_STATE:
            return self.do_qr_scan(app, screen, events)

    # ---------------------------------------------------------
    # HOOK: Cleanup when leaving our custom states
    # ---------------------------------------------------------
    def pibooth_state_exit(self, app, state):
        if state.name == CUSTOM_STATE:
            self.keyboard = None
            self.entering_password = False
        if state.name == QR_SCAN_STATE and self.qr_cam is not None:
            self.qr_cam.release()
            self.qr_cam = None

    # ---------------------------------------------------------
    # WIFI SETUP STATE
    # ---------------------------------------------------------
    def do_wifi_setup(self, app, screen, events):
        font = get_pygame_font(app.config.getint('WINDOW', 'text_size'))

        if not self.entering_password:
            self.draw_network_list(screen, font)

            for event in events:
                if event.type == pygame.MOUSEBUTTONDOWN:
                    pos = event.pos

                    # Skip WiFi
                    if self.skip_rect.collidepoint(pos):
                        self.done = True
                        return "wait"

                    # Scroll
                    if self.up_rect.collidepoint(pos):
                        self.scroll_offset = max(0, self.scroll_offset - 1)

                    if self.down_rect.collidepoint(pos):
                        if self.scroll_offset + 6 < len(self.networks):
                            self.scroll_offset += 1

                    # Select network
                    for rect, idx in self.network_rects:
                        if rect.collidepoint(pos):
                            self.selected = idx
                            self.entering_password = True
                            self.keyboard = OnScreenKeyboard(screen, font)

                    # QR scan
                    if self.qr_rect.collidepoint(pos):
                        return QR_SCAN_STATE

        else:
            self.draw_password_screen(screen, font)

            for event in events:
                result = self.keyboard.handle_event(event)
                if result == "OK":
                    ssid = self.networks[self.selected]["ssid"]
                    if self.wifi.connect(ssid, self.keyboard.text):
                        return CONNECTED_STATE
                    else:
                        return FAILED_STATE

        pygame.display.update()
        return None

    # ---------------------------------------------------------
    # FAILED STATE
    # ---------------------------------------------------------
    def do_failed_screen(self, app, screen, events):
        screen.fill((0, 0, 0))
        font = get_pygame_font(app.config.getint('WINDOW', 'text_size'))

        msg = font.render("Connection failed", True, (255, 0, 0))
        screen.blit(msg, (200, 100))

        retry_rect = pygame.Rect(150, 250, 200, 80)
        back_rect = pygame.Rect(400, 250, 200, 80)
        skip_rect = pygame.Rect(150, 350, 450, 80)

        pygame.draw.rect(screen, (80, 80, 80), retry_rect)
        pygame.draw.rect(screen, (80, 80, 80), back_rect)
        pygame.draw.rect(screen, (120, 0, 0), skip_rect)

        screen.blit(font.render("Retry", True, (255, 255, 255)), (210, 275))
        screen.blit(font.render("Back", True, (255, 255, 255)), (470, 275))
        screen.blit(font.render("Skip WiFi", True, (255, 255, 255)), (330, 375))

        for event in events:
            if event.type == pygame.MOUSEBUTTONDOWN:
                pos = event.pos
                if retry_rect.collidepoint(pos):
                    self.entering_password = True
                    return CUSTOM_STATE
                if back_rect.collidepoint(pos):
                    self.entering_password = False
                    return CUSTOM_STATE
                if skip_rect.collidepoint(pos):
                    self.done = True
                    return "wait"

        pygame.display.update()
        return None

    # ---------------------------------------------------------
    # CONNECTED STATE
    # ---------------------------------------------------------
    def do_connected_screen(self, app, screen):
        screen.fill((0, 0, 0))
        font = get_pygame_font(app.config.getint('WINDOW', 'text_size'))

        msg = font.render("Connected!", True, (0, 255, 0))
        screen.blit(msg, (250, 200))

        pygame.display.update()

        pygame.time.delay(1500)
        self.done = True
        return "wait"

    # ---------------------------------------------------------
    # QR SCAN STATE
    # ---------------------------------------------------------
    def do_qr_scan(self, app, screen, events):
        font = get_pygame_font(app.config.getint('WINDOW', 'text_size'))

        screen.fill((0, 0, 0))
        msg = font.render("Scan WiFi QR Code", True, (255, 255, 255))
        screen.blit(msg, (200, 40))

        # Start camera if not already running
        if self.qr_cam is None:
            self.qr_cam = cv2.VideoCapture(0)

        ret, frame = self.qr_cam.read()
        if ret:
            frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            frame_surface = pygame.surfarray.make_surface(frame_rgb.swapaxes(0, 1))
            screen.blit(frame_surface, (100, 120))

            codes = decode(frame)
            if codes:
                data = codes[0].data.decode()
                ssid, password = self.parse_wifi_qr(data)

                if ssid:
                    self.qr_cam.release()
                    self.qr_cam = None

                    if self.wifi.connect(ssid, password):
                        return CONNECTED_STATE
                    else:
                        return FAILED_STATE

        back_rect = pygame.Rect(100, 500, 200, 60)
        pygame.draw.rect(screen, (80, 80, 80), back_rect)
        back_txt = font.render("Back", True, (255, 255, 255))
        screen.blit(back_txt, (160, 515))
        self.qr_back_rect = back_rect

        for event in events:
            if event.type == pygame.MOUSEBUTTONDOWN:
                if self.qr_back_rect.collidepoint(event.pos):
                    if self.qr_cam is not None:
                        self.qr_cam.release()
                        self.qr_cam = None
                    return CUSTOM_STATE

        pygame.display.update()
        return None

    # ---------------------------------------------------------
    # UI HELPERS
    # ---------------------------------------------------------
    def draw_signal_bars(self, screen, x, y, strength):
        bars = int(strength / 25)  # 0–4
        colors = [(80, 80, 80)] * 4
        for i in range(bars):
            colors[i] = (0, 255, 0)

        for i in range(4):
            rect = pygame.Rect(x + (i * 12), y - (i * 5), 10, 10 + (i * 5))
            pygame.draw.rect(screen, colors[i], rect)

    def draw_network_list(self, screen, font):
        screen.fill((0, 0, 0))

        title = font.render("Select WiFi Network", True, (255, 255, 255))
        screen.blit(title, (100, 40))

        # Skip button
        skip_rect = pygame.Rect(600, 40, 180, 60)
        pygame.draw.rect(screen, (120, 0, 0), skip_rect)
        skip_txt = font.render("Skip", True, (255, 255, 255))
        screen.blit(skip_txt, (650, 55))
        self.skip_rect = skip_rect

        # Scrollable list
        y = 150
        visible_networks = self.networks[self.scroll_offset:self.scroll_offset + 6]
        self.network_rects = []

        for i, net in enumerate(visible_networks):
            ssid = net["ssid"]
            signal = net["signal"]

            rect = pygame.Rect(100, y, 500, 60)
            color = (255, 255, 0) if (self.scroll_offset + i) == self.selected else (255, 255, 255)
            pygame.draw.rect(screen, (50, 50, 50), rect)

            txt = font.render(ssid, True, color)
            screen.blit(txt, (120, y + 15))

            self.draw_signal_bars(screen, 500, y + 45, signal)

            self.network_rects.append((rect, self.scroll_offset + i))
            y += 70

        # Scroll buttons
        up_rect = pygame.Rect(650, 150, 100, 60)
        down_rect = pygame.Rect(650, 220, 100, 60)
        pygame.draw.rect(screen, (80, 80, 80), up_rect)
        pygame.draw.rect(screen, (80, 80, 80), down_rect)

        up_txt = font.render("↑", True, (255, 255, 255))
        down_txt = font.render("↓", True, (255, 255, 255))
        screen.blit(up_txt, (685, 165))
        screen.blit(down_txt, (685, 235))

        self.up_rect = up_rect
        self.down_rect = down_rect

        # QR Scan button
        qr_rect = pygame.Rect(100, 500, 500, 60)
        pygame.draw.rect(screen, (0, 80, 160), qr_rect)
        qr_txt = font.render("Scan QR Code", True, (255, 255, 255))
        screen.blit(qr_txt, (250, 515))
        self.qr_rect = qr_rect

    def draw_password_screen(self, screen, font):
        screen.fill((0, 0, 0))

        ssid = self.networks[self.selected]["ssid"]
        title = font.render(f"Password for {ssid}", True, (255, 255, 255))
        screen.blit(title, (100, 40))

        masked = "*" * len(self.keyboard.text)
        pw_txt = font.render(masked, True, (255, 255, 0))
        screen.blit(pw_txt, (100, 120))

        self.keyboard.draw()

    # ---------------------------------------------------------
    # QR PARSER
    # ---------------------------------------------------------
    def parse_wifi_qr(self, data):
        # Expected format: WIFI:T:WPA;S:MySSID;P:MyPassword;;
        if not data.startswith("WIFI:"):
            return None, None

        ssid = None
        password = None

        parts = data[5:].split(";")
        for part in parts:
            if part.startswith("S:"):
                ssid = part[2:]
            elif part.startswith("P:"):
                password = part[2:]

        return ssid, password