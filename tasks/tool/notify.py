from alasio.base.scheduler.task_entry import alasio_task
from alasio.logger import logger

from module.config.texts import option_name
from module.notify import CHANNELS, EVENTS, channel_config, handle_notify, notify_lang, text


class Notify:
    """
    The card 通知: its button sends a test message, whatever the switches of the events say
    """

    def __init__(self, config, device=None):
        self.config = config
        self.device = device

    @alasio_task('Notify')
    def run(self):
        """
        Returns:
            bool: If the message was sent
        """
        logger.hr('Notify test', level=1)
        setting = self.config.Notify
        logger.attr('推送方式', option_name('Notify', 'Channel', setting.Channel))
        channel = channel_config(self.config)
        if not channel:
            if setting.Channel in CHANNELS:
                logger.warning('没有发送：密钥没有填写，或者缺少附加参数')
            else:
                logger.warning('没有发送：先选一个推送方式并填写密钥（或者在「调试设置」里写好 OnePush 配置）')
            return False
        lang = notify_lang(self.config)
        name = self.config.config_name
        sent = handle_notify(
            channel,
            title=text(lang, 'APC 测试消息', 'APC test message'),
            content=text(lang, f'收到这条就说明推送设置好了。\n配置：{name}',
                         f'The notifications work.\nConfig: {name}'))
        if not sent:
            logger.error('测试消息发送失败，原因见上一行。检查密钥有没有多余的空格，以及网络能不能访问这个服务')
            return False
        logger.info('测试消息已发送，看一眼手机')
        if not any(getattr(setting, arg) for arg in EVENTS.values()):
            logger.warning('所有事件的开关都是关闭的，除了测试消息什么都不会推送')
        return True
