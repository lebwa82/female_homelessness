require 'json'
require 'ostruct'

module Rails
  def self.application
    OpenStruct.new(reloader: Object.new.tap do |value|
      def value.to_prepare(&block)
        block.call
      end
    end)
  end
end

module Telegram
  class IncomingMessageService
    attr_reader :inbox, :params

    def initialize(name, params)
      @inbox = OpenStruct.new(channel: OpenStruct.new(bot_name: name))
      @params = params
    end

    def output
      { content: telegram_params_message_content,
        content_attributes: telegram_params_content_attributes }
    end

    private

    def callback_query_params?
      params.key?(:callback_query)
    end

    def callback_query_data
      params.dig(:callback_query, :data)
    end

    def telegram_params_message_content
      callback_query_params? ? callback_query_data : params.dig(:message, :text)
    end

    def telegram_params_content_attributes
      { 'in_reply_to_external_id' => 19 }
    end
  end
end

load File.expand_path('../deploy/timeweb/telegram_callback.rb', __dir__)

def callback_attributes(author, data: 'certificate:confirm', bot: 'nevidima_bot')
  params = { callback_query: { data: data, from: author,
                               message: { from: { first_name: 'Другое' } } } }
  Telegram::IncomingMessageService.new(bot, params).output.fetch(:content_attributes)
end

first_name = 'nevidimy_telegram_first_name'
author = { first_name: ' Тест ', last_name: 'Лишнее', username: 'extra', id: 12 }
expected = { 'in_reply_to_external_id' => 19,
             'nevidimy_telegram_callback_data' => 'certificate:confirm', first_name => 'Тест' }
raise 'unexpected_callback_profile_fields' unless callback_attributes(author) == expected
raise 'wrong_callback_has_profile' if callback_attributes(author, data: 'human').key?(first_name)
raise 'other_bot_has_profile' if callback_attributes(author, bot: 'other_bot').key?(first_name)
['', ' ', "Тест\nИмя", 'я' * 65, "\xff".force_encoding('UTF-8'), 4, nil].each do |bad_name|
  raise 'malformed_callback_profile' if callback_attributes({ first_name: bad_name }).key?(first_name)
end
raise 'missing_callback_profile' if callback_attributes(nil).key?(first_name)

fixtures = JSON.parse(STDIN.read, symbolize_names: true)
puts JSON.generate(fixtures.map { |f| Telegram::IncomingMessageService.new(f[:bot_name], f[:params]).output })
