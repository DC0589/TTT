from django.db import migrations, models
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ("tracker", "0056_mockinterviewsession_question_style_and_more"),
    ]

    operations = [
        migrations.CreateModel(
            name="DatabaseStorageSnapshot",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("checked_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("usage", models.JSONField()),
            ],
        ),
    ]
