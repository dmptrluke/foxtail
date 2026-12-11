import datetime

import django.db.models.functions.comparison
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('events', '0022_event_color_scheme'),
    ]

    operations = [
        migrations.AddField(
            model_name='event',
            name='timezone',
            field=models.CharField(
                choices=[
                    ('Pacific/Auckland', 'New Zealand'),
                    ('Pacific/Chatham', 'Chatham Islands'),
                    ('Australia/Sydney', 'Sydney / Canberra'),
                    ('Australia/Melbourne', 'Melbourne'),
                    ('Australia/Brisbane', 'Brisbane'),
                    ('Australia/Adelaide', 'Adelaide'),
                    ('Australia/Perth', 'Perth'),
                    ('Australia/Darwin', 'Darwin'),
                    ('Australia/Hobart', 'Hobart'),
                ],
                default='Pacific/Auckland',
                help_text='Dates and times are local to the event.',
                max_length=64,
            ),
        ),
        migrations.AddConstraint(
            model_name='event',
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        'timezone__in',
                        [
                            'Pacific/Auckland',
                            'Pacific/Chatham',
                            'Australia/Sydney',
                            'Australia/Melbourne',
                            'Australia/Brisbane',
                            'Australia/Adelaide',
                            'Australia/Perth',
                            'Australia/Darwin',
                            'Australia/Hobart',
                        ],
                    )
                ),
                name='events_event_timezone_valid',
            ),
        ),
        migrations.AlterModelOptions(
            name='event',
            options={
                'ordering': [
                    models.OrderBy(
                        models.Func(
                            models.F('timezone'),
                            models.ExpressionWrapper(
                                models.F('start')
                                + django.db.models.functions.comparison.Coalesce(
                                    'start_time', models.Value(datetime.time(0, 0))
                                ),
                                output_field=models.DateTimeField(),
                            ),
                            function='timezone',
                            output_field=models.DateTimeField(),
                        )
                    ),
                    'pk',
                ]
            },
        ),
    ]
