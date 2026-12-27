def filter_country(rows, country):
    dist=[]
    for row in rows:
        if(row["country"]==country):
            dist.append(row)
    return dist

def sum_units(rows):
    total=0
    for row in rows:
        total+=row["quantity"]
    return total    