"""Views for managing HR contacts and calls."""
import csv

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from ..forms import HRCallForm, HRContactForm
from ..models import HRCall, HRContact
from ..permissions import staff_required, student_required
from ..services.account_lock import managed_students
from .mock import _csv_safe


@student_required
@require_GET
def student_hr_contacts(request):
    """Display student's HR contacts with two tabs: Calls and Interview Contacts."""
    contacts = request.user.hr_contacts.select_related("interview")
    calls = HRCall.objects.filter(student=request.user).select_related("hr_contact").order_by("-call_date")
    
    return render(request, "tracker/student/hr_contacts.html", {
        "hr_contacts": contacts,
        "hr_calls": calls,
    })


@student_required
@require_http_methods(["GET", "POST"])
def student_add_hr_contact(request):
    """Add a new HR contact."""
    if request.method == "POST":
        form = HRContactForm(request.POST)
        if form.is_valid():
            contact = form.save(commit=False)
            contact.student = request.user
            contact.save()
            messages.success(request, f"HR contact '{contact.name}' added successfully.")
            return redirect("student_hr_contacts")
    else:
        form = HRContactForm()
    
    return render(request, "tracker/student/hr_contact_form.html", {"form": form})


@student_required
@require_http_methods(["GET", "POST"])
def student_edit_hr_contact(request, pk):
    """Edit an existing HR contact."""
    contact = get_object_or_404(HRContact, pk=pk, student=request.user)
    
    if request.method == "POST":
        form = HRContactForm(request.POST, instance=contact)
        if form.is_valid():
            with transaction.atomic():
                contact = form.save()
                if contact.interview_id:
                    interview = contact.interview
                    interview.hr_name = contact.name
                    interview.hr_contact_number = contact.mobile_number
                    interview.hr_email = contact.email
                    interview.company_name = contact.company
                    interview.save()
            messages.success(request, f"HR contact '{contact.name}' updated successfully.")
            return redirect("student_hr_contacts")
    else:
        form = HRContactForm(instance=contact)
    
    return render(request, "tracker/student/hr_contact_form.html", {"form": form})


@student_required
@require_POST
def student_delete_hr_contact(request, pk):
    """Delete an HR contact."""
    contact = get_object_or_404(HRContact, pk=pk, student=request.user)
    contact_name = contact.name
    contact.delete()
    messages.success(request, f"HR contact '{contact_name}' deleted successfully.")
    return redirect("student_hr_contacts")


@student_required
@require_http_methods(["GET", "POST"])
def student_add_hr_call(request):
    """Log a call with an HR contact."""
    if request.method == "POST":
        form = HRCallForm(request.POST, student=request.user)
        if form.is_valid():
            call = form.save(commit=False)
            call.student = request.user
            call.save()
            messages.success(request, "Call logged successfully.")
            return redirect("student_hr_contacts")
    else:
        # Pre-populate hr_contact field if passed as query parameter
        initial = {}
        hr_contact_id = request.GET.get("hr_contact")
        if hr_contact_id:
            if not hr_contact_id.isdecimal():
                raise Http404("HR contact not found")
            initial["hr_contact"] = get_object_or_404(
                HRContact, pk=hr_contact_id, student=request.user
            )
        
        form = HRCallForm(initial=initial, student=request.user)
    
    return render(request, "tracker/student/hr_call_form.html", {"form": form})


@student_required
@require_http_methods(["GET", "POST"])
def student_edit_hr_call(request, pk):
    """Edit a call record."""
    call = get_object_or_404(HRCall, pk=pk, student=request.user)
    
    if request.method == "POST":
        form = HRCallForm(request.POST, instance=call, student=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Call updated successfully.")
            return redirect("student_hr_contacts")
    else:
        form = HRCallForm(instance=call, student=request.user)
    
    return render(request, "tracker/student/hr_call_form.html", {"form": form})


@student_required
@require_POST
def student_delete_hr_call(request, pk):
    """Delete a call record."""
    call = get_object_or_404(HRCall, pk=pk, student=request.user)
    call.delete()
    messages.success(request, "Call deleted successfully.")
    return redirect("student_hr_contacts")


@staff_required
@require_GET
def admin_hr_contacts(request):
    """List HR contact details uploaded by the staff member's students."""
    contacts = HRContact.objects.filter(
        student__in=managed_students(request.user)
    ).select_related("student").order_by(
        "student__username", "-created_at", "pk"
    )
    page_obj = Paginator(contacts, 25).get_page(request.GET.get("page"))
    return render(request, "tracker/admin/hr_contacts.html", {"page_obj": page_obj})


@staff_required
@require_GET
def admin_hr_contacts_export(request):
    """Export all managed students and their HR details."""
    students = managed_students(request.user).order_by("username", "pk").prefetch_related("hr_contacts")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="student-hr-details.csv"'
    writer = csv.writer(response)
    writer.writerow(["Student username", "Student name", "Company", "HR name", "HR mobile", "HR email"])
    for student in students:
        for contact in student.hr_contacts.all() or [None]:
            row = [
                student.username, student.get_full_name() or student.username,
                contact.company if contact else "",
                contact.name if contact else "",
                contact.mobile_number if contact else "",
                contact.email if contact else "",
            ]
            writer.writerow([_csv_safe(value) for value in row])
    return response


@staff_required
@require_GET
def admin_student_hr_contacts(request, student_id):
    """View a managed student's HR details."""
    student = get_object_or_404(managed_students(request.user), pk=student_id)
    return render(request, "tracker/admin/student_hr_contacts.html", {
        "student": student,
        "hr_contacts": student.hr_contacts.all(),
    })


