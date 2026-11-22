"""
Instructions: Ticket Price Calculator

1. Store the age directly in a variable, for example:  age = 10.

2. Use if, elif, and else statements to determine the ticket price.

3. Apply these conditions: - Below 5 years: Free - 5 to 12 years: ₹100 - 13 to 59 years: ₹200 - 60 years and above: ₹150

4. Print the ticket price based on the predefined age.
"""


age  = 1

if age<5:
    print("Free")
elif age>=5 and age <=12:
    print("₹100")

elif age>=13 and age<=59:
    print("₹200")
else:
    print("₹150")