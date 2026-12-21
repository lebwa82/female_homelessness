# Keep Telegram actions machine-readable without showing callback codes to staff.
# Deploy the compatible Agent Bot parser before enabling this initializer.
module NevidimyTelegramCallback
  BOT_NAMES = %w[nevidima_bot_mvp_bot nevidima_bot].freeze
  DATA_ATTRIBUTE = 'nevidimy_telegram_callback_data'.freeze
  FIRST_NAME_ATTRIBUTE = 'nevidimy_telegram_first_name'.freeze
  RECEIVED_AT_ATTRIBUTE = 'nevidimy_received_at_ms'.freeze
  HANDOFF_UPDATE_ATTRIBUTE = 'nevidimy_handoff_update_id'.freeze

  private

  def nevidimy_callback?
    BOT_NAMES.include?(inbox.channel.bot_name) && callback_query_params? &&
      callback_query_data.is_a?(String) && callback_query_data.bytesize.between?(1, 64)
  end

  def telegram_params_message_content
    return super unless nevidimy_callback?

    keyboard = params.dig(:callback_query, :message, :reply_markup, :inline_keyboard)
    button = keyboard.flatten(1).find do |item|
      item.respond_to?(:key?) && item[:callback_data] == callback_query_data
    end if keyboard.is_a?(Array)
    label = button&.[](:text)
    return 'Нажата кнопка Telegram (название недоступно).' unless label.is_a?(String) && !label.strip.empty?

    "Нажата кнопка: «#{label}»."
  end

  def telegram_params_content_attributes
    attributes = super
    return attributes unless BOT_NAMES.include?(inbox.channel.bot_name)

    if nevidimy_callback?
      data = callback_query_data
      attributes = attributes.merge(DATA_ATTRIBUTE => data)
      if data == 'human' && params[:update_id].is_a?(Integer)
        attributes[HANDOFF_UPDATE_ATTRIBUTE] = params[:update_id]
      end
      if data == 'certificate:confirm' && (name = telegram_callback_first_name)
        attributes[FIRST_NAME_ATTRIBUTE] = name
      end
    end
    received_at = params[RECEIVED_AT_ATTRIBUTE] || params[RECEIVED_AT_ATTRIBUTE.to_sym]
    # Unix milliseconds, bounded against malformed/future values. Old queued
    # work remains measurable; no source timestamp is inferred from user text.
    now_ms = (Time.now.to_f * 1000).to_i
    if received_at.is_a?(Integer) && received_at.between?(1_577_836_800_000, now_ms + 300_000)
      attributes = attributes.merge(RECEIVED_AT_ATTRIBUTE => received_at)
    end
    attributes
  end

  def telegram_callback_first_name
    author = params.dig(:callback_query, :from)
    name = author[:first_name] if author.respond_to?(:key?)
    return unless name.is_a?(String) && name.encoding == Encoding::UTF_8 && name.valid_encoding?
    return unless name.bytesize.between?(1, 256) && !name.match?(/[[:cntrl:]]/)

    name = name.strip
    name if name.length.between?(1, 64)
  end
end

Rails.application.reloader.to_prepare do
  Telegram::IncomingMessageService.prepend(NevidimyTelegramCallback)
end
