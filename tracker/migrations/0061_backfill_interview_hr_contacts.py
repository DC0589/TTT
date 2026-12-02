from django.db import migrations
from django.db.models import Q


def backfill_contacts(apps, schema_editor):
    Interview = apps.get_model("tracker", "Interview")
    HRContact = apps.get_model("tracker", "HRContact")
    alias = schema_editor.connection.alias
    interviews = Interview.objects.using(alias).filter(
        ~Q(hr_name="") | ~Q(hr_contact_number="") | ~Q(hr_email="")
    )
    existing = HRContact.objects.using(alias).filter(
        interview_id__isnull=False
    ).values("interview_id")
    for interview in interviews.exclude(pk__in=existing).iterator():
        HRContact.objects.using(alias).create(
            student_id=interview.student_id,
            interview_id=interview.pk,
            name=interview.hr_name,
            mobile_number=interview.hr_contact_number,
            email=interview.hr_email,
            company=interview.company_name,
        )


class Migration(migrations.Migration):
    dependencies = [("tracker", "0060_hrcontact_hrcall")]

    operations = [migrations.RunPython(backfill_contacts, migrations.RunPython.noop)]
