import pygame
import sys

# 初始化pygame
pygame.init()

# 设置窗口
window_size = (300, 300)
screen = pygame.display.set_mode(window_size)
pygame.display.set_caption("10Hz Red Blink")

# 颜色定义
RED = (255, 0, 0)
BLACK = (0, 0, 0)

# 时钟和频率设置
clock = pygame.time.Clock()
blink_frequency = 10  # Hz
blink_interval = 1000 // (2 * blink_frequency)  # 半周期时间（毫秒）

# 闪烁状态
blink_state = False
last_blink_time = 0

running = True
while running:
    current_time = pygame.time.get_ticks()

    # 检查退出事件
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                running = False

    # 10Hz闪烁逻辑
    if current_time - last_blink_time >= blink_interval:
        blink_state = not blink_state
        last_blink_time = current_time

    # 绘制
    if blink_state:
        screen.fill(RED)
    else:
        screen.fill(BLACK)

    pygame.display.flip()
    clock.tick(60)  # 60 FPS渲染

pygame.quit()
sys.exit()