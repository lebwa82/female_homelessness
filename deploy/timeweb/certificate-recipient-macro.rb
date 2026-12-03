# Run explicitly inside the current Chatwoot Rails runtime after backend deployment.
account = Account.find(Integer(ENV.fetch('CHATWOOT_ACCOUNT_ID', '1')))
admin = account.account_users.where(role: :administrator).order(:id).first&.user
raise 'account administrator required' unless admin

name = 'Одобрить выдачу сертификата'
actions = [{
  'action_name' => 'add_private_note',
  'action_params' => ['[women-help:certificate-recipient-approved]']
}]
Account.transaction do
  macro = account.macros.find_or_initialize_by(name: name, visibility: :global)
  if macro.new_record?
    macro.assign_attributes(actions: actions, created_by: admin, updated_by: admin)
    macro.save!
  elsif macro.actions.as_json != actions
    raise 'existing certificate recipient macro was edited; preserve it and review manually'
  end
end
puts({certificate_recipient_macro_ready: name}.to_json)
